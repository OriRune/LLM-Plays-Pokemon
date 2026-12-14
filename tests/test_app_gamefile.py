"""WP8.63: the person's own game file is checked, told about in plain words, and never touched."""
from __future__ import annotations

import os
import stat

import pytest

from harness.app import gamefile, starting_points
from harness.gen3.profiles import FIRERED_US_V10


def cartridge(code=b"BPRE", revision=0, title=b"POKEMON FIRE", size=4096):
    data = bytearray(size)
    data[0xA0:0xAC], data[0xAC:0xB0], data[0xB2], data[0xBC] = title.ljust(12, b"\0"), code, 0x96, revision
    return bytes(data)


@pytest.mark.parametrize("data, kind, says", [
    (b"", "not_a_game", "16 MB"), (b"hello" * 400, "not_a_game", ".gba"), (b"PK\x03\x04" + b"x" * 400, "zipped", "Unpack"),
    (cartridge(b"BPGE", title=b"POKEMON LEAF"), "other_game", "LeafGreen"), (cartridge(b"BPEE"), "other_game", "Emerald"),
    (cartridge(b"AMKE", title=b"MARIOKART"), "other_game", "MARIOKART"), (cartridge(b"BPRD"), "other_version", "German"),
    (cartridge(revision=1), "other_version", "1.1"), (cartridge(), "changed", "unchanged copy")])
def test_each_wrong_file_is_named_for_what_it_is(tmp_path, data, kind, says):
    path = tmp_path / "some game.gba"
    path.write_bytes(data)
    before = path.stat()
    found = gamefile.check(path)
    assert (found.ok, found.kind) == (False, kind)
    assert says in f"{found.title} {found.text}"
    assert path.read_bytes() == data and path.stat().st_mtime_ns == before.st_mtime_ns
    for word in ("SHA", "ROM", "hash", "BPRE"):
        assert word not in f"{found.title} {found.text}"


def test_files_that_cannot_be_read(tmp_path):
    assert gamefile.check(tmp_path / "gone.gba").kind == "unreadable"
    assert not gamefile.check(tmp_path).ok and not gamefile.check("").ok and not gamefile.check("a\0b").ok
    if os.getuid():
        path = tmp_path / "locked.gba"
        path.write_bytes(cartridge())
        path.chmod(0)
        assert gamefile.check(path).kind == "unreadable"
        path.chmod(stat.S_IRUSR | stat.S_IWUSR)


def test_typed_and_dropped_addresses(tmp_path):
    path = tmp_path / "my game é.gba"
    path.write_bytes(cartridge())
    for typed in (f'"{path}"', f"  {path} ", path.as_uri()):
        assert gamefile.check(typed).path == str(path), typed


def test_the_browser_stays_in_its_places(tmp_path):
    home, other = tmp_path / "home", tmp_path / "other"
    (home / "Games").mkdir(parents=True)
    other.mkdir()
    (home / ".secret").mkdir()
    (home / "leak").symlink_to(other)
    (home / "a.gba").write_bytes(b"x" * 9)
    (home / "letter.txt").write_text("private")
    top = gamefile.browse(None, [home])
    assert [f["name"] for f in top["folders"]] == ["Games"] and top["parent"] is None
    assert [(f["name"], f["size"]) for f in top["files"]] == [("a.gba", 9)] and "letter" not in str(top)
    assert gamefile.browse(str(home / "Games"), [home])["parent"] == str(home)
    for bad in (str(other), str(home / "Games" / ".." / ".."), str(home / "leak"), "/", "relative", "/etc"):
        with pytest.raises(PermissionError):
            gamefile.browse(bad, [home])
    with pytest.raises(FileNotFoundError):
        gamefile.browse(str(home / "nope"), [home])


def test_a_dropped_file_is_found_by_name_and_size(tmp_path):
    (tmp_path / "a" / "b").mkdir(parents=True)
    (tmp_path / "a" / "game.gba").write_bytes(b"x" * 5)
    (tmp_path / "a" / "b" / "game.gba").write_bytes(b"x" * 7)
    assert gamefile.find_dropped("game.gba", 7, [tmp_path]) == tmp_path / "a" / "b" / "game.gba"
    assert gamefile.find_dropped("game.gba", 8, [tmp_path]) is None
    assert gamefile.find_dropped("../a/game.gba", 5, [tmp_path]) == tmp_path / "a" / "game.gba"


@pytest.mark.rom
def test_the_right_file_and_its_starting_points(tmp_path, rom_path, monkeypatch):
    before = os.stat(rom_path)
    found = gamefile.check(rom_path)
    assert found.ok and found.sha1 == FIRERED_US_V10.rom_sha1
    told = []
    names = starting_points.make(rom_path, tmp_path / "states", lambda *a: told.append(a))
    assert {starting_points.BEGINNING, starting_points.BEDROOM} <= set(names)
    assert starting_points.ready(tmp_path / "states", found.sha1) and not starting_points.ready(tmp_path / "states", "other")
    committed = gamefile.Path(__file__).resolve().parents[1] / "states" / "firered"
    for name in names:  # the same saves the project ships for itself
        assert (tmp_path / "states" / f"{name}.state").read_bytes() == (committed / f"{name}.state").read_bytes()
    assert told[0][0] == 0 and all(step <= steps for step, steps, _ in told)
    (tmp_path / "states" / f"{starting_points.BEDROOM}.state").write_bytes(b"broken")
    assert not starting_points.ready(tmp_path / "states", found.sha1)
    assert os.stat(rom_path).st_mtime_ns == before.st_mtime_ns and sorted(p.name for p in tmp_path.iterdir()) == ["states"]
