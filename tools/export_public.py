"""Export the public release from this lab repo: an allowlist of files, no git history, then a scan (WP8.68).

    python tools/export_public.py OUT_DIR            # copy the allowlist into OUT_DIR (new or empty), then scan it
    python tools/export_public.py OUT_DIR --check    # only scan OUT_DIR

The export is one-way: a release is made by exporting into a fresh folder and copying that into the public
repository. Only files git tracks here (or new files it does not ignore) are exported, and only those the allowlist names (``ALLOW``, minus
``EXCLUDE``), so nothing in ``runs/``, ``states/``, ``configs/``, notes, fixtures, ``vendor/`` or the ROM can
leave by accident. This script itself is lab-only: it names what it looks for.

The scan fails (exit 1, one line per finding) on:
- an e-mail address that is not a noreply address (font licences' author addresses are allowed in their
  licence files only),
- the lab user's name or home and mount paths (``orion``, ``/home/`` but the example ``/home/you/``, ``/mnt/``),
- API keys (``sk-or-``, ``sk-``, ``ghp_``, ``github_pat_``, AWS, private key blocks) and the key held in
  ``api_key.txt`` if that file exists here,
- ROM files (by extension and by the GBA header checksum), save states and saves,
- images (``.png`` and others: run frames and mGBA states are PNGs), unless listed in ``ALLOWED_IMAGES``,
- base64 blobs of ``BASE64_LIMIT`` characters or more,
- name tables: a file holding ``NAME_TABLE_SHARE`` or more of the game's species, move, item, ability or
  nature names (as the lab copy or the ROM gives them),
- files over ``MAX_BYTES``,
- files with secret-looking names (``api_key.txt``, ``.env``, ``*.pem``).

It prints a manifest (path and size) and a total. The scan reads every file as bytes, so binary files
(fonts) are searched too.
"""
from __future__ import annotations

import argparse
import fnmatch
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# --- what is exported -----------------------------------------------------------------------------------

ALLOW = (
    "LICENSE",
    "NOTICE",
    "pyproject.toml",
    "harness/**",
    # What a person needs to build the emulator.
    "tools/build_mgba.sh",
    "tools/mgba-0.10.5-python-bindings.patch",
    "tools/setup_mgba.md",
    "tools/check_mgba.py",
    # Checking that a model server answers text, image and JSON requests.
    "tools/probe_model.py",
    # The app's starting points play the opening from the person's ROM with these two scripts
    # (harness/app/starting_points.py loads them by path, so no import shows they are needed).
    "tools/build_states.py",
    "tools/build_state_s0.py",
    # Documentation and starter configs written for players (none yet: added after the app is merged).
    "docs/user/**",
    "configs/starter/**",
    # Tests that need no ROM-derived fixture, no save state, no config of the lab and no name table: each passes
    # in a fresh export with no ROM (WP8.68), and the prompt snapshots they compare with (fake games only).
    "tests/conftest.py",
    "tests/test_boundary.py",
    "tests/test_commentary.py",
    "tests/test_goal_menu.py",
    "tests/test_history_lines.py",
    "tests/test_knowledge_loop.py",
    "tests/test_loop.py",
    "tests/test_loop_team.py",
    "tests/test_memory.py",
    "tests/test_model_client.py",
    "tests/test_prompt.py",
    "tests/test_reply.py",
    "tests/test_rom_names.py",
    "tests/test_runlog.py",
    "tests/test_stuck.py",
    "tests/test_textedit.py",
    "tests/test_thinking.py",
    "tests/test_tips.py",
    "tests/test_watched_bridge.py",
    "tests/snapshots/baseline.txt",
    "tests/snapshots/commentary_knowledge.txt",
    "tests/snapshots/commentary_notes.txt",
    "tests/snapshots/full.txt",
    "tests/snapshots/mid_run.txt",
    "tests/snapshots/pixels_only.txt",
    "tests/snapshots/text_only.txt",
    "tests/snapshots/tips_full.txt",
)

#: Files that take another place in the export: the players' README is the public repository's front page.
RENAME = {"docs/user/README.md": "README.md"}

EXCLUDE = (
    # The name tables generated from pret: the public harness reads them from the person's ROM.
    "harness/gen3/profiles/firered_us_v10_data/names.py",
    "harness/gen3/profiles/leafgreen_us_v10.py",           # LeafGreen is on hold and lab-only
    "harness/gen3/profiles/leafgreen_us_v10_symbols.py",
    "**/__pycache__/**",
    "*.pyc",
)

ALLOWED_IMAGES: tuple[str, ...] = ()
"""Image files the export may hold (none yet). Run frames and save states are PNGs, so every other image fails."""

# --- what the scan refuses ------------------------------------------------------------------------------

MAX_BYTES = 1_000_000
BASE64_LIMIT = 4096
NAME_TABLE_SHARE = 0.40
"""Share of one name table a file may not reach. The lab's names.py holds all of each; the most any other
file holds is about a quarter of the item names (flags.py, whose identifiers name hidden items)."""

ROM_EXTENSIONS = {".gba", ".gb", ".gbc", ".nds", ".agb", ".bin", ".ips", ".ups", ".bps"}
SAVE_EXTENSIONS = {".state", ".sav", ".srm", ".sgm", ".ss0", ".ss1", ".ss2", ".ss3", ".ss4", ".ss5", ".ss6",
                   ".ss7", ".ss8", ".ss9", ".fla", ".eep"}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".tga", ".ppm"}
SECRET_NAMES = {"api_key.txt", ".env", ".envrc", "credentials.json", "settings.local.json", ".netrc"}
SECRET_SUFFIXES = (".pem", ".key", ".p12")

EMAIL = re.compile(rb"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
NOREPLY = re.compile(rb"(?:^|[.+@])noreply|no-reply", re.I)
# Third-party licence notices must keep their authors' addresses (SIL OFL: the copyright line stays).
# The fonts carry the same lines in their own name tables.
LICENCE_EMAILS = {
    "harness/web/static/fonts/PressStart2P-OFL.txt": {b"cody@zone38.net"},
    "harness/web/static/fonts/PressStart2P-Regular.ttf": {b"cody@zone38.net"},
    "harness/web/static/fonts/VT323-OFL.txt": {b"peter.hull@oikoi.com"},
    "harness/web/static/fonts/VT323-Regular.ttf": {b"peter.hull@oikoi.com"},
}
# Made-up keys the tests send to a fake server, allowed in their own test file only.
FAKE_KEYS = {
    "tests/test_model_client.py": {b"sk-test-9f8e7d6c5b4a-SECRET"},
}
PRIVATE = (
    (re.compile(rb"orion", re.I), "the lab user's name"),
    (re.compile(rb"/home/(?!you/)"), "a home path"),   # /home/you/... is the pages' own example
    (re.compile(rb"/mnt/"), "a mount path"),
)
KEYS = (
    (re.compile(rb"sk-or-[A-Za-z0-9_-]{8,}"), "an OpenRouter key"),
    (re.compile(rb"(?<![A-Za-z0-9_-])sk-[A-Za-z0-9_-]{20,}"), "an API key (sk-)"),
    (re.compile(rb"ghp_[A-Za-z0-9]{20,}"), "a GitHub token"),
    (re.compile(rb"github_pat_[A-Za-z0-9_]{20,}"), "a GitHub token"),
    (re.compile(rb"AKIA[0-9A-Z]{16}"), "an AWS key"),
    (re.compile(rb"-----BEGIN [A-Z ]*PRIVATE KEY-----"), "a private key"),
)
BASE64 = re.compile(rb"[A-Za-z0-9+/]{%d,}={0,2}" % BASE64_LIMIT)


@dataclass(frozen=True)
class Finding:
    path: str
    problem: str

    def __str__(self) -> str:
        return f"{self.path}: {self.problem}"


# --- export ---------------------------------------------------------------------------------------------

def _matches(path: str, patterns) -> bool:
    for pattern in patterns:
        if pattern.endswith("/**") and (path + "/").startswith(pattern[:-2]):
            return True
        if fnmatch.fnmatch(path, pattern) or fnmatch.fnmatch(Path(path).name, pattern):
            return True
    return False


def tracked_files(root: Path = ROOT) -> list[str]:
    """Files git tracks, and new files it does not ignore (so a release can be checked before its commit)."""
    out = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=root,
                         capture_output=True, check=True).stdout
    return sorted(p for p in out.decode("utf-8").split("\0") if p)


def selected(files: list[str]) -> list[str]:
    return [p for p in files if _matches(p, ALLOW) and not _matches(p, EXCLUDE)]


def export(out_dir: Path, root: Path = ROOT) -> list[str]:
    """Copy the allowlist into ``out_dir`` (made if missing; must be empty). Returns the paths copied."""
    out_dir = Path(out_dir)
    if out_dir.exists() and any(out_dir.iterdir()):
        raise SystemExit(f"{out_dir} is not empty: export into a new or empty folder")
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = selected(tracked_files(root))
    for rel in paths:
        source = root / rel
        if source.is_symlink() or not source.is_file():
            continue                     # the ROM, runs and vendor are links in a worktree; never follow them
        target = out_dir / RENAME.get(rel, rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    return paths


# --- scan -----------------------------------------------------------------------------------------------

def _is_gba_rom(data: bytes) -> bool:
    """A GBA cartridge header: the fixed byte 0x96 at 0xB2 and a matching complement check at 0xBD."""
    if len(data) < 0xC0 or data[0xB2] != 0x96:
        return False
    return (-(sum(data[0xA0:0xBD]) + 0x19)) & 0xFF == data[0xBD]


def _name_sets() -> dict[str, set[str]]:
    """The game's name tables, from the lab copy, else from the ROM POKEMON_ROM names. Empty if neither."""
    keys = ("species", "move", "item", "ability", "nature")
    tables = None
    try:
        from harness.gen3.profiles.firered_us_v10_data import names as lab
        tables = {f"{k}{form}": getattr(lab, f"{k.upper()}{form.upper()}") for k in keys
                  for form in ("_rom_names", "_names")}
    except ImportError:
        rom = os.environ.get("POKEMON_ROM")
        if rom and Path(rom).is_file():
            from harness.emu.bridge import MgbaBridge
            from harness.gen3.profiles import FIRERED_US_V10
            from harness.gen3.profiles.rom_names import read_tables
            read = read_tables(MgbaBridge(rom), FIRERED_US_V10.symbols)
            tables = {f"{k}{form}": getattr(read, f"{k}{form}") for k in keys for form in ("_rom_names", "_names")}
    if tables is None:
        return {}
    return {key: {n for n in table.values() if len(n) >= 3 and any(c.isalpha() for c in n)}
            for key, table in tables.items()}


def _name_pattern(sets: dict[str, set[str]]) -> re.Pattern | None:
    every = set().union(*sets.values()) if sets else set()
    if not every:
        return None
    alternatives = "|".join(re.escape(n) for n in sorted(every, key=len, reverse=True))
    return re.compile(r"(?<![A-Za-z0-9])(" + alternatives + r")(?![A-Za-z0-9])")


def _api_key_text(root: Path) -> list[bytes]:
    path = root / "api_key.txt"
    if not path.is_file():
        return []
    return [m.group(0) for m in re.finditer(rb"sk-or-[A-Za-z0-9-]{8,}", path.read_bytes())]


def scan_file(rel: str, data: bytes, names=None, secrets: list[bytes] = ()) -> list[Finding]:
    out: list[Finding] = []
    name = Path(rel).name
    suffix = Path(rel).suffix.lower()
    if len(data) > MAX_BYTES:
        out.append(Finding(rel, f"{len(data)} bytes, over {MAX_BYTES}"))
    if suffix in ROM_EXTENSIONS or _is_gba_rom(data):
        out.append(Finding(rel, "a ROM file"))
    if suffix in SAVE_EXTENSIONS:
        out.append(Finding(rel, "a save state or save file"))
    if suffix in IMAGE_EXTENSIONS and rel not in ALLOWED_IMAGES:
        out.append(Finding(rel, "an image (run frames and save states are PNGs)"))
    if data.startswith(b"\x89PNG") and suffix not in IMAGE_EXTENSIONS:
        out.append(Finding(rel, "PNG data under another name"))
    if name in SECRET_NAMES or name.endswith(SECRET_SUFFIXES):
        out.append(Finding(rel, "a file name that holds secrets"))
    allowed = LICENCE_EMAILS.get(rel, set())
    for match in sorted({m.group(0) for m in EMAIL.finditer(data)}):
        if match not in allowed and not NOREPLY.search(match):
            out.append(Finding(rel, "an e-mail address"))
            break
    fakes = FAKE_KEYS.get(rel, set())
    for pattern, what in PRIVATE + KEYS:
        for found in pattern.finditer(data):
            if found.group(0) in fakes:
                continue
            line = data.count(b"\n", 0, found.start()) + 1
            out.append(Finding(rel, f"{what} (line {line})"))
            break
    for secret in secrets:
        if secret and secret in data:
            out.append(Finding(rel, "the key from api_key.txt"))
    if BASE64.search(data):
        out.append(Finding(rel, f"a base64-like blob of {BASE64_LIMIT}+ characters"))
    if names is not None:
        sets, pattern = names
        if pattern is not None:
            hits = set(pattern.findall(data.decode("utf-8", errors="replace")))
            for key, table in sets.items():
                share = len(hits & table) / len(table) if table else 0.0
                if share >= NAME_TABLE_SHARE:
                    out.append(Finding(rel, f"a name table: {share:.0%} of the game's {key.replace('_', ' ')}"))
                    break
    return out


def scan(out_dir: Path, root: Path = ROOT) -> tuple[list[Finding], list[tuple[str, int]]]:
    """Every finding in ``out_dir`` and the manifest (path, size). Fails if the name check cannot run."""
    out_dir = Path(out_dir)
    sets = _name_sets()
    findings: list[Finding] = []
    if not sets:
        findings.append(Finding(".", "cannot check for name tables: no lab copy of the names and no POKEMON_ROM"))
    names = (sets, _name_pattern(sets))
    secrets = _api_key_text(root)
    manifest: list[tuple[str, int]] = []
    for path in sorted(out_dir.rglob("*")):
        rel = path.relative_to(out_dir).as_posix()
        if path.is_symlink():
            findings.append(Finding(rel, "a symbolic link"))
            continue
        if path.is_dir():
            if path.name == ".git":
                findings.append(Finding(rel, "git history"))
            continue
        data = path.read_bytes()
        manifest.append((rel, len(data)))
        findings.extend(scan_file(rel, data, names, secrets))
    return findings, manifest


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("out_dir", type=Path)
    ap.add_argument("--check", action="store_true", help="only scan OUT_DIR, copy nothing")
    ap.add_argument("--quiet", action="store_true", help="print the totals, not every file")
    args = ap.parse_args(argv)
    if not args.check:
        export(args.out_dir)
    elif not args.out_dir.is_dir():
        print(f"{args.out_dir} is not a folder", file=sys.stderr)
        return 2
    findings, manifest = scan(args.out_dir)
    if not args.quiet:
        for rel, size in manifest:
            print(f"{size:>10}  {rel}")
    total = sum(size for _, size in manifest)
    print(f"{len(manifest)} files, {total} bytes")
    if findings:
        print(f"FAILED: {len(findings)} findings", file=sys.stderr)
        for finding in findings:
            print(f"  {finding}", file=sys.stderr)
        return 1
    print("scan passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
