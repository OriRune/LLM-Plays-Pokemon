"""Is this file the right game? The person's own copy, checked by what is in it (never by its name).

The file is only read: nothing here copies, moves or writes it, and only its path is remembered. A wrong file is told
in words a person can act on: not a Game Boy Advance game, another game, another version or language, a changed copy,
or a file that cannot be read.

Also here: the small file browser of the start page (``browse``), limited to the person's home folder and mounted
drives, and ``find_dropped``, which looks for a file dropped on the page by its name and size (a browser does not tell
a page where a dropped file is).
"""
from __future__ import annotations

import hashlib
import os
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable

from harness.gen3.profiles import FIRERED_US_V10, LEAFGREEN_US_V10

GAME_NAME = "Pokémon FireRed, US version 1.0"
MAX_SIZE = 64 << 20
"""Largest file read at all: a cartridge of this console is at most 32 MB."""
HEADER = 0xC0
SUFFIXES = (".gba", ".agb", ".bin")
MAX_LISTED = 500
FIND_SECONDS = 4.0
FIND_FOLDERS = 30_000
FIND_DEPTH = 7

#: The last letter of a game code is the cartridge's language.
LANGUAGES = {"E": "US", "J": "Japanese", "F": "French", "D": "German", "S": "Spanish", "I": "Italian", "P": "European"}
#: Other games of the family, by the first three letters of the code, for a message that names what was picked.
GAMES = {"BPR": "Pokémon FireRed", "BPG": "Pokémon LeafGreen", "AXV": "Pokémon Ruby", "AXP": "Pokémon Sapphire",
         "BPE": "Pokémon Emerald"}


@dataclass(frozen=True)
class GameFile:
    ok: bool
    kind: str
    """``right``, ``not_a_game``, ``zipped``, ``other_game``, ``other_version``, ``changed``, ``unreadable``."""
    title: str
    text: str
    path: str = ""
    sha1: str = ""

    def public(self) -> dict[str, Any]:
        return asdict(self)


_UNCHANGED = " Your file was not changed."


def _no(kind: str, title: str, text: str, path: Path | str, sha1: str = "") -> GameFile:
    return GameFile(False, kind, title, text + _UNCHANGED, str(path), sha1)


def clean_path(text: str) -> Path:
    """The path in what a person typed or pasted: quotes, spaces around it, ``~`` and ``file://`` are understood."""
    text = str(text).strip()
    if len(text) > 1 and text[0] == text[-1] and text[0] in "\"'":
        text = text[1:-1]
    if text.startswith("file://"):
        from urllib.parse import unquote, urlsplit

        text = unquote(urlsplit(text).path)
    return Path(text).expanduser()


def check(path: Path | str) -> GameFile:
    """Read the file and say whether it is the game this app plays."""
    path = clean_path(str(path)) if not isinstance(path, Path) else path
    if not str(path) or "\x00" in str(path) or not path.is_absolute():
        return GameFile(False, "unreadable", "We need the whole address of the file",
                        "It starts with a slash, for example /home/you/Games/game.gba. Or press “Choose a file”.", str(path))
    try:
        if path.is_dir():
            return GameFile(False, "unreadable", "That is a folder", "Please choose the game file inside it.", str(path))
        size = path.stat().st_size
        if size > MAX_SIZE:
            return _no("not_a_game", "This is not a Game Boy Advance game",
                       "The file is too big for one. The right file usually ends in .gba and is 16 MB.", path)
        data = path.read_bytes()
    except FileNotFoundError:
        return GameFile(False, "unreadable", "There is no file there",
                        "Check the address for a typing mistake, or press “Choose a file”. If it is on a USB stick, "
                        "is the stick plugged in?", str(path))
    except PermissionError:
        return _no("unreadable", "We are not allowed to open this file",
                   "Another user of this computer owns it. Copy it into your own folder and choose that copy.", path)
    except OSError:
        return _no("unreadable", "This file could not be read",
                   "It may be damaged, or on a drive that is not answering. Try a copy of it.", path)
    return check_bytes(data, path)


def check_bytes(data: bytes, path: Path | str) -> GameFile:
    if data[:4] in (b"PK\x03\x04", b"7z\xbc\xaf") or data[:4] == b"Rar!":
        return _no("zipped", "This file is still packed",
                   "The game is inside it. Unpack it first (usually: right-click, “Extract here”), then choose the file "
                   "that ends in .gba.", path)
    if len(data) < HEADER or data[0xB2] != 0x96:
        return _no("not_a_game", "This is not a Game Boy Advance game",
                   "The right file usually ends in .gba and is 16 MB.", path)
    sha1 = hashlib.sha1(data).hexdigest()
    profile = FIRERED_US_V10
    if sha1 == profile.rom_sha1:
        return GameFile(True, "right", "That’s the right game", GAME_NAME, str(path), sha1)
    code = data[0xAC:0xB0].decode("ascii", "replace")
    revision = data[0xBC]
    family, language = GAMES.get(code[:3]), LANGUAGES.get(code[3:4], "another language’s")
    if code == LEAFGREEN_US_V10.game_code:
        return _no("other_game", "This is Pokémon LeafGreen",
                   f"LLM Plays Pokemon only works with {GAME_NAME} for now. LeafGreen is its sister game, but its insides are "
                   "different.", path, sha1)
    if family is None or code[:3] != "BPR":
        title = data[0xA0:0xAC].split(b"\x00")[0].decode("ascii", "replace").strip()
        shown = family or (f"“{title}”" if title.isprintable() and title else "another game")
        return _no("other_game", "This is a different game",
                   f"You picked {shown}. LLM Plays Pokemon only works with {GAME_NAME} for now.", path, sha1)
    if code != profile.game_code:
        return _no("other_version", "This is a different version of the game",
                   f"You picked the {language} version of FireRed. LLM Plays Pokemon reads the game’s memory, so it only works "
                   "with the US version 1.0 for now.", path, sha1)
    if revision != profile.revision:
        return _no("other_version", "This is a different version of the game",
                   f"You picked FireRed version 1.{revision}. LLM Plays Pokemon reads the game’s memory, so it only works with "
                   "the US version 1.0 for now.", path, sha1)
    return _no("changed", "This copy was changed",
               "It says it is FireRed US 1.0, but something in it differs: a translation, a fan-made change, a cheat or "
               "a damaged copy. LLM Plays Pokemon needs an unchanged copy.", path, sha1)


# ---------------------------------------------------------------------------------------------- choosing a file


def _real(path: Path | str) -> Path:
    return Path(os.path.realpath(path))


def default_roots(home: Path | None = None, user: str | None = None, mounts: Iterable[Path] | None = None) -> list[Path]:
    """The places the browser may show: the home folder, and the drives mounted for this person."""
    home = home or Path.home()
    user = user or home.name
    found = [home]
    if mounts is None:
        mounts = []
        for base in (Path("/media") / user, Path("/run/media") / user, Path("/mnt"), Path("/Volumes")):
            try:
                mounts += sorted(p for p in base.iterdir() if p.is_dir())
            except OSError:
                continue
    for m in mounts:
        if _real(m) not in [_real(f) for f in found]:
            found.append(Path(m))
    return found


def inside_roots(path: Path, roots: Iterable[Path]) -> bool:
    """Links are followed first, so a link that leads out of the allowed places is outside them."""
    path = _real(path)
    return any(path == _real(r) or _real(r) in path.parents for r in roots)


def _label(root: Path, home: Path) -> str:
    return "Home folder" if _real(root) == _real(home) else root.name


def browse(folder: str | None, roots: list[Path]) -> dict[str, Any]:
    """One folder for the page's file browser: its folders and its game files. Hidden names and other files are left out.

    Raises ``PermissionError`` for a folder outside ``roots``, ``FileNotFoundError`` for one that is not there."""
    places = [{"name": _label(r, roots[0]), "path": str(r)} for r in roots]
    here = Path(folder) if folder else roots[0]
    if "\x00" in str(here) or not here.is_absolute() or not inside_roots(here, roots):
        raise PermissionError("That folder is outside your home folder and drives.")
    if not here.is_dir():
        raise FileNotFoundError("That folder is not there any more.")
    folders, files, hidden = [], [], 0
    try:
        with os.scandir(here) as entries:
            listed = sorted(entries, key=lambda e: e.name.casefold())
    except PermissionError:
        raise PermissionError("We are not allowed to look into that folder.") from None
    for entry in listed:
        if entry.name.startswith("."):
            continue
        try:
            if entry.is_dir():
                if inside_roots(Path(entry.path), roots):
                    folders.append({"name": entry.name, "path": entry.path})
            elif entry.name.lower().endswith(SUFFIXES):
                files.append({"name": entry.name, "path": entry.path, "size": entry.stat().st_size})
            else:
                hidden += 1
        except OSError:
            continue
    top = any(_real(here) == _real(r) for r in roots)
    return {"path": str(here), "name": _label(here, roots[0]) if top else here.name,
            "parent": None if top else str(here.parent), "places": places, "folders": folders[:MAX_LISTED],
            "files": files[:MAX_LISTED], "others": hidden, "cut": len(folders) > MAX_LISTED or len(files) > MAX_LISTED}


def find_dropped(name: str, size: int, roots: list[Path], seconds: float = FIND_SECONDS) -> Path | None:
    """The file of that name and size under ``roots``, nearest to the top first; None when it is not found in time."""
    name = os.path.basename(str(name))
    if not name or not isinstance(size, int) or not 0 < size <= MAX_SIZE:
        return None
    until = time.monotonic() + seconds
    level = [Path(r) for r in roots]
    looked = 0
    for _ in range(FIND_DEPTH):
        below: list[Path] = []
        for folder in level:
            looked += 1
            if looked > FIND_FOLDERS or time.monotonic() > until:
                return None
            try:
                with os.scandir(folder) as entries:
                    for entry in entries:
                        try:
                            if entry.name == name and entry.is_file() and entry.stat().st_size == size \
                                    and inside_roots(Path(entry.path), roots):
                                return Path(entry.path)
                            if not entry.name.startswith(".") and entry.is_dir(follow_symlinks=False) \
                                    and entry.name not in ("node_modules", "__pycache__"):
                                below.append(Path(entry.path))
                        except OSError:
                            continue
            except OSError:
                continue
        level = below
    return None
