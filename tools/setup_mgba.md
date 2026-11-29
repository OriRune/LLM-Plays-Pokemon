# mGBA setup

The harness drives mGBA in-process through its Python bindings. Those bindings are
deprecated upstream and are not packaged for Python 3.12, so we build them from the
official source.

## Build

From the project root, with `.venv` already created:

    tools/build_mgba.sh

This clones mGBA at tag `0.10.5` (commit `26b7884b`) into `build/mgba-src`, applies
`tools/mgba-0.10.5-python-bindings.patch`, builds `libmgba.so` and the bindings into
`build/mgba-build`, and writes `mgba-local.pth` into the virtualenv so `import mgba`
works. It needs gcc, cmake, make and git, and no system packages beyond those: PNG
support comes from the libpng bundled with mGBA.

Check it with:

    .venv/bin/python tools/check_mgba.py "Pokemon Fire Red.gba" /tmp/mgba-check

which loads the ROM, runs frames, presses buttons and writes two PNGs.

## Why the patch and the odd flags

Two things stop a stock build from importing:

- mGBA's headers declare the e-Reader card-scanning functions unconditionally, but the
  code is only compiled when FFmpeg is enabled. The bindings wrap every declared
  function, so the import fails on undefined symbols. The patch puts the declarations
  behind `#ifdef USE_FFMPEG`. We do not need e-Reader scanning.
- `IntList` is declared in a utility header but defined in the debugger. Building with
  `-DUSE_DEBUGGERS=ON` provides it.

## Things to know

- Save states are tied to the core version. Everything in `states/` was made with
  0.10.5. Do not change the tag without rebuilding the states.
- `build/` is git-ignored. Rebuilding from scratch takes about a minute.
- Measured on this machine: about 1,700 frames per second with video on.
- The same input script gives byte-identical frames on repeated runs.
