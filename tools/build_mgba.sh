#!/usr/bin/env bash
# Build libmgba and its Python bindings from the official source, for the project virtualenv.
# Usage: tools/build_mgba.sh   (run from the project root; needs gcc, cmake, make, git, .venv)
# See tools/setup_mgba.md for what this does and why.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TAG=0.10.5
SRC="$ROOT/build/mgba-src"
OUT="$ROOT/build/mgba-build"
VENV="$ROOT/.venv"

[ -x "$VENV/bin/python" ] || { echo "missing $VENV; create it first (python3 -m venv .venv)"; exit 1; }
"$VENV/bin/pip" install -q setuptools wheel cffi cached-property Pillow

if [ ! -d "$SRC" ]; then
  git clone -q --depth 1 --branch "$TAG" https://github.com/mgba-emu/mgba.git "$SRC"
  git -C "$SRC" apply "$ROOT/tools/mgba-$TAG-python-bindings.patch"
fi

mkdir -p "$OUT"
cd "$OUT"
export VIRTUAL_ENV="$VENV" PATH="$VENV/bin:$PATH"
cmake "$SRC" -DCMAKE_BUILD_TYPE=Release \
  -DBUILD_PYTHON=ON -DBUILD_SHARED=ON -DBUILD_STATIC=OFF \
  -DBUILD_QT=OFF -DBUILD_SDL=OFF -DBUILD_LIBRETRO=OFF \
  -DBUILD_GL=OFF -DBUILD_GLES2=OFF -DBUILD_GLES3=OFF -DUSE_EPOXY=OFF \
  -DUSE_PNG=ON -DUSE_ZLIB=ON -DUSE_DEBUGGERS=ON \
  -DUSE_FFMPEG=OFF -DUSE_DISCORD_RPC=OFF -DUSE_EDITLINE=OFF -DUSE_GDB_STUB=OFF \
  -DUSE_LUA=OFF -DENABLE_SCRIPTING=OFF -DUSE_SQLITE3=OFF -DUSE_ELF=OFF \
  -DUSE_LIBZIP=OFF -DUSE_MINIZIP=OFF -DUSE_LZMA=OFF > cmake.log 2>&1
make -j"$(nproc)" > make.log 2>&1

# The bindings land in python/lib.<platform>-cpython-<version>/; python/lib.c (made by cffi) must not match.
LIB="$(find "$OUT/python" -mindepth 1 -maxdepth 1 -type d -name 'lib.*' | head -n 1)"
[ -n "$LIB" ] || { echo "the bindings were not built: see $OUT/make.log"; exit 1; }
SITE="$("$VENV/bin/python" -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')"
echo "$LIB" > "$SITE/mgba-local.pth"
"$VENV/bin/python" -c 'import mgba.core; print("mgba bindings import ok")'
