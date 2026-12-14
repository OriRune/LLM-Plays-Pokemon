"""The starting points: the saves a game (and the practice turns) begin from, made from the person's own game file.

    python -m harness.app.starting_points --rom FILE --out DIR

plays the fixed opening of ``tools/build_states.py`` and ``tools/build_state_s0.py`` (about 15 seconds) in a folder
beside ``DIR``, checks every save by loading it again, reads the game's pictures once, and only then puts the folder in
place: a half-made set is never used. Progress goes to standard output as one JSON object a line
(``{"step", "steps", "text"}``, then ``{"done": true}`` or ``{"error": "..."}``).

Nothing here needs ``vendor/pret``: the addresses are in the committed tables and the two scripts.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import importlib.util
import json
import os
import shutil
import sys
from pathlib import Path
from types import ModuleType
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "tools"
MANIFEST = "made.json"
VERSION = 1
"""Goes up when the scripts change what the saves are, so an older set is made again."""

BEGINNING, BEDROOM = "s0_new_game", "s1_bedroom"


class StartingPointError(Exception):
    pass


def _tool(name: str) -> ModuleType:
    """A script of ``tools/`` as a module (it is a folder of scripts, not a package)."""
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, TOOLS / f"{name}.py")
    if spec is None or spec.loader is None:
        raise StartingPointError(f"{TOOLS / name}.py is missing")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def ready(folder: Path, rom_sha1: str) -> bool:
    """A whole set made from that game file by this version is there."""
    try:
        made = json.loads((Path(folder) / MANIFEST).read_text(encoding="utf-8"))
        return (made["version"] == VERSION and made["rom_sha1"] == rom_sha1
                and all(hashlib.sha256((Path(folder) / f"{n}.state").read_bytes()).hexdigest() == digest
                        for n, digest in made["states"].items()) and bool(made["states"]))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False


def make(rom: Path, out: Path, tell: Callable[[int, int, str], None]) -> list[str]:
    """Make the set in ``out``. ``tell(step, steps, text)`` is called as it goes. Returns the names."""
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.icons import read_badges, read_icon
    from harness.gen3.profiles import FIRERED_US_V10

    bs, s0 = _tool("build_states"), _tool("build_state_s0")
    out = Path(out)
    work = out.with_name(out.name + ".making")
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    steps = len(bs.STAGES) + 3
    try:
        tell(0, steps, "Opening the game")
        bridge = MgbaBridge(rom)
        FIRERED_US_V10.check_rom(bridge)
        if not read_icon(bridge, FIRERED_US_V10, 1) or len(read_badges(bridge, FIRERED_US_V10)) != 8:
            raise StartingPointError("the game's pictures could not be read")
        game = bs.Game(bridge, work)
        with contextlib.redirect_stdout(sys.stderr):  # the scripts' own lines
            s0.stage_new_game(game)
        saved = list(game.saved)
        bridge = MgbaBridge(rom)
        game = bs.Game(bridge, work)
        for n, stage in enumerate(bs.STAGES, 1):
            tell(n, steps, "Playing the first minutes")
            game.stage = stage.__name__.removeprefix("stage_")
            with contextlib.redirect_stdout(sys.stderr):
                stage(game)
        tell(steps - 2, steps, "Checking every starting point")
        saved += game.saved
        bs.after_digests(saved, work, rom)
        made = {"version": VERSION, "rom_sha1": bridge.rom_sha1(), "core": bridge.core_version(),
                "states": {s.name: hashlib.sha256((work / f"{s.name}.state").read_bytes()).hexdigest() for s in saved}}
        (work / MANIFEST).write_text(json.dumps(made, indent=1) + "\n", encoding="utf-8")
        old = out.with_name(out.name + ".old")
        shutil.rmtree(old, ignore_errors=True)
        if out.exists():
            os.replace(out, old)
        os.replace(work, out)
        shutil.rmtree(old, ignore_errors=True)
        tell(steps, steps, "Done")
        return [s.name for s in saved]
    except bs.StageError as exc:
        raise StartingPointError(f"the opening did not play as it should: {exc}") from None
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Make the starting points from a game file.")
    parser.add_argument("--rom", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    stdout = sys.stdout

    def say(value: dict[str, Any]) -> None:
        print(json.dumps(value, ensure_ascii=False), file=stdout, flush=True)

    try:
        names = make(args.rom, args.out, lambda step, steps, text: say({"step": step, "steps": steps, "text": text}))
    except Exception as exc:  # noqa: BLE001 - the page shows it, whatever it is
        say({"error": f"{type(exc).__name__}: {exc}"})
        return 1
    say({"done": True, "states": names})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
