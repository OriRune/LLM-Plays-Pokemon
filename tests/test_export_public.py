"""tools/export_public.py: the allowlist export and the scan that guards it (WP8.68). Lab-only."""
from __future__ import annotations

import base64
import importlib.util
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
HAVE_LAB = importlib.util.find_spec("harness.gen3.profiles.firered_us_v10_data.names") is not None


def _load():
    spec = importlib.util.spec_from_file_location("export_public", ROOT / "tools" / "export_public.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module          # dataclasses look the module up while the class is made
    spec.loader.exec_module(module)
    return module


ex = _load()
pytestmark = pytest.mark.skipif(shutil.which("git") is None or not HAVE_LAB,
                                reason="needs git and the lab copy of the name tables")


def _rom_header() -> bytes:
    data = bytearray(0x100)
    data[0xA0:0xAC] = b"POKEMON FIRE"
    data[0xAC:0xB0] = b"BPRE"
    data[0xB2] = 0x96
    data[0xBD] = (-(sum(data[0xA0:0xBD]) + 0x19)) & 0xFF
    return bytes(data)


def test_a_dry_export_passes_the_scan(tmp_path):
    out = tmp_path / "public"
    paths = ex.export(out)
    findings, manifest = ex.scan(out)
    assert findings == [], [str(f) for f in findings]
    got = {rel for rel, _ in manifest}
    assert {"LICENSE", "NOTICE", "pyproject.toml", "harness/gen3/profiles/rom_names.py",
            "tools/build_mgba.sh", "tools/mgba-0.10.5-python-bindings.patch", "tests/conftest.py"} <= got
    assert "harness/gen3/profiles/firered_us_v10_data/names.py" not in got
    assert not any(rel.startswith(("runs/", "states/", "configs/", "vendor/", "tests/fixtures/", "docs/research/"))
                   for rel in got)
    assert not any(rel.endswith((".state", ".gba", ".png")) for rel in got)
    assert "tools/export_public.py" not in got and not (out / ".git").exists()
    assert len(paths) >= len(got)
    with pytest.raises(SystemExit, match="not empty"):
        ex.export(out)


def test_the_scripts_the_app_loads_by_path_are_exported(tmp_path):
    """The app's starting points load two scripts of tools/ by path; the first public release lacked them and
    the start page could not make its saves (Dec 15, 2026)."""
    import re
    from harness.app import starting_points
    source = Path(starting_points.__file__).read_text(encoding="utf-8")
    names = set(re.findall(r'_tool\("(\w+)"\)', source))
    assert names >= {"build_states", "build_state_s0"}
    out = tmp_path / "public"
    ex.export(out)
    for name in names:
        assert (out / "tools" / f"{name}.py").is_file(), name


PLANTS = {
    "harness/contact.py": (b"WRITE_TO = 'someone@example.com'\n", "e-mail"),
    "harness/who.py": (b"# made by Orion\n", "user's name"),
    "harness/where.py": (b"PATH = '/home/someone/game.gba'\n", "home path"),
    "harness/models.py": (b"MODELS = '/mnt/models'\n", "mount path"),
    "harness/key1.py": (b"KEY = 'sk-or-v1-0123456789abcdef'\n", "OpenRouter"),
    "harness/key2.py": (b"KEY = 'sk-abcdefghijklmnopqrstuvwxyz0123'\n", "API key"),
    "harness/key3.py": (b"TOKEN = 'ghp_abcdefghijklmnopqrstuvwxyz0123'\n", "GitHub"),
    "states/s1.state": (b"\x89PNG\r\n\x1a\n....", "save state"),
    "runs/turn_1.png": (b"\x89PNG\r\n\x1a\n....", "image"),
    "frame.dat": (b"\x89PNG\r\n\x1a\n....", "PNG data"),
    "game.dat": (_rom_header(), "ROM"),
    "Pokemon.gba": (b"x", "ROM"),
    "api_key.txt": (b"key\n", "secrets"),
    "harness/blob.py": (b"DATA = '" + base64.b64encode(bytes(range(256)) * 16) + b"'\n", "base64"),
    "big.txt": (b"a\n" * 600_000, "over"),
}


def test_every_planted_bad_file_fails_the_scan(tmp_path):
    out = tmp_path / "public"
    (out / "harness").mkdir(parents=True)
    (out / "harness" / "ok.py").write_text("print('fine')  # 38229992+OriRune@users.noreply.github.com\n")
    for rel, (data, _) in PLANTS.items():
        path = out / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    findings, _ = ex.scan(out)
    by_path: dict[str, list[str]] = {}
    for finding in findings:
        by_path.setdefault(finding.path, []).append(finding.problem)
    assert "harness/ok.py" not in by_path
    for rel, (_, words) in PLANTS.items():
        assert any(words in problem for problem in by_path.get(rel, [])), (rel, by_path.get(rel))


def test_a_name_table_fails_and_a_few_names_do_not(tmp_path):
    from harness.gen3.profiles.firered_us_v10_data import names
    out = tmp_path / "public"
    out.mkdir()
    table = "\n".join(f"    {i}: {n!r}," for i, n in names.SPECIES_NAMES.items())
    (out / "species.py").write_text("SPECIES = {\n" + table + "\n}\n", encoding="utf-8")
    (out / "moves.py").write_text("\n".join(names.MOVE_ROM_NAMES[i] for i in range(1, 200)), encoding="utf-8")
    (out / "few.py").write_text("# Charmander used Scratch, then a Potion.\n", encoding="utf-8")
    findings, _ = ex.scan(out)
    flagged = {f.path for f in findings if "name table" in f.problem}
    assert flagged == {"species.py", "moves.py"}


def test_licence_addresses_and_fake_keys_are_allowed_only_where_they_belong(tmp_path):
    out = tmp_path / "public"
    fonts = out / "harness" / "web" / "static" / "fonts"
    fonts.mkdir(parents=True)
    (fonts / "VT323-OFL.txt").write_text("Copyright 2011, The VT323 Project Authors (peter.hull@oikoi.com)\n")
    (out / "tests").mkdir()
    (out / "tests" / "test_model_client.py").write_text('KEY = "sk-test-9f8e7d6c5b4a-SECRET"\n')
    (out / "tests" / "test_other.py").write_text('KEY = "sk-test-9f8e7d6c5b4a-SECRET"\n')
    (out / "notes.txt").write_text("(peter.hull@oikoi.com)\n")
    findings, _ = ex.scan(out)
    assert {f.path for f in findings} == {"tests/test_other.py", "notes.txt"}


def test_check_mode_scans_without_copying(tmp_path, capsys):
    out = tmp_path / "public"
    out.mkdir()
    (out / "ok.py").write_text("x = 1\n")
    assert ex.main([str(out), "--check"]) == 0
    assert "scan passed" in capsys.readouterr().out
    (out / "bad.state").write_bytes(b"x")
    assert ex.main([str(out), "--check", "--quiet"]) == 1
    assert sorted(p.name for p in out.iterdir()) == ["bad.state", "ok.py"]
