"""Build the S0 start state, states/firered/s0_new_game.state: a new game at the start of its intro.

    .venv/bin/python tools/build_state_s0.py
        Write the state into states/firered/ and add (or replace) its entry in manifest.json and
        README.md there. Run it after tools/build_states.py (which keeps the entry on a rebuild).
    .venv/bin/python tools/build_state_s0.py --out DIR
        The same into DIR (registering only if DIR already has a manifest.json); prints the entry,
        so two runs can be compared.

S0 ("New game", WP7.40) starts where a model first has something to do in a new game: the first
frame at which the intro waits for input. From power-on the script waits for the title screen
(``CB2_TitleScreenRun``) and presses START until it leaves it (the first START skips the title's
animation); with no save file the main menu offers only NEW GAME and passes straight to the intro
(src/main_menu.c), so no choice is made on the way. The state is saved on the first frame at which
the CONTROLS guide's page 1 takes keys: ``Task_ControlsGuide_HandleInput`` runs and the palette fade
that shows the page has ended (src/oak_speech.c). Everything before it (the title, the main menu)
needs only START and shows nothing to read; from here on every screen of the intro is the model's:
the three CONTROLS pages, the three pages of text over Pikachu, Oak's speech, the BOY / GIRL
question, the player's naming screen, "So your name is X." with YES / NO, the rival's list of names
(NEW NAME and four presets), his naming screen or the preset's "...Er, was it X?", and the closing
scene, which ends with the player standing in the bedroom (map 4.1).

The options are the game's own for a new game: text speed MID and battle scene ON (src/new_game.c,
SetDefaultOptions). Without a save file the main menu has no OPTION entry, so a player cannot change
them before the intro; the other states have FAST and OFF because tools/build_states.py sets them in
the bedroom through the start menu, and a game played on from S0 keeps MID and ON until the model
changes them there. No name, gender or rival name is chosen: the save blocks hold none yet.

The emulator is deterministic: two runs give identical game memory and frames.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for path in (ROOT, ROOT / "tools"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import build_states as bs  # noqa: E402  (Game, digests, manifest and README formats)
from harness.core.interfaces import Button as K  # noqa: E402

NAME = "s0_new_game"
SHOWS = ("S0 start: a new game, power-on to the first frame of the intro that takes keys: the CONTROLS "
         "guide's page 1 (\"The various buttons will be explained in the order of their importance.\", "
         "A next); no name, gender or rival chosen; options the game's own (text MID, battle scene ON)")
TASK_CONTROLS = bs.cb("Task_ControlsGuide_HandleInput")   # src/oak_speech.c
CB2_NEW_GAME_SCENE = bs.cb("CB2_NewGameScene")
TEXT_SPEED_MID = 1      # OPTIONS_TEXT_SPEED_MID (include/constants/global.h)


def stage_new_game(g: bs.Game):
    """Power-on -> title -> (no save: straight into the intro) -> the CONTROLS page taking keys."""
    g.stage = "s0_new_game"
    g.wait(lambda: g.cb2() == bs.CB2_TITLE, 3000, "title screen")
    g.press_until(K.START, lambda: g.cb2() != bs.CB2_TITLE, 20, "exit from the title screen")
    g.wait(lambda: g.cb2() == CB2_NEW_GAME_SCENE and g.has_task(TASK_CONTROLS) and not g.fade_active(),
           600, "the CONTROLS guide taking keys")
    g.check(g.options() == (TEXT_SPEED_MID, False), f"a new game should have text MID, scene ON: {g.options()}")
    g.check(g.party_count() == 0, "a party before the intro")
    g.save(NAME, SHOWS)


def entry_for(game: bs.Game, out: Path) -> dict:
    """The manifest entry, with the after-load digest taken the way build_states.py does."""
    bs.after_digests(game.saved, out)
    s = game.saved[-1]
    return {"map": [s.pos[2], s.pos[3]], "pos": [s.pos[0], s.pos[1]], "party": [list(p) for p in s.party],
            "shows": s.shows, "frame_sha256": s.frame_sha256, "ram_sha256": s.ram_sha256,
            "after_sha256": s.after_sha256, "builder": "tools/build_state_s0.py"}


def register(out: Path, entry: dict):
    """Add or replace the S0 entry in out/manifest.json and out/README.md."""
    manifest_path, readme_path = out / "manifest.json", out / "README.md"
    manifest = json.loads(manifest_path.read_text())
    manifest["states"][NAME] = entry
    manifest_path.write_text(json.dumps(manifest, indent=1) + "\n")
    row = bs.readme_row(NAME, entry)
    lines = [l for l in readme_path.read_text().splitlines(keepends=True) if not l.startswith(f"| `{NAME}`")]
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    readme_path.write_text("".join(lines) + row)


def run(out: Path) -> dict:
    from harness.emu.bridge import MgbaBridge
    out.mkdir(parents=True, exist_ok=True)
    game = bs.Game(MgbaBridge(bs.ROM), out)
    stage_new_game(game)
    entry = entry_for(game, out)
    if (out / "manifest.json").exists():
        register(out, entry)
    return entry


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, default=bs.OUT, help="output folder (default states/firered)")
    args = parser.parse_args(argv)
    try:
        entry = run(args.out)
    except bs.StageError as error:
        raise SystemExit(f"FAILED {error}")
    print(json.dumps({NAME: entry}, indent=1))


if __name__ == "__main__":
    main()
