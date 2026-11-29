"""Shared fixtures. Tests marked ``rom`` skip themselves without the ROM or the bindings."""
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _rom_path() -> Path:
    return Path(os.environ.get("POKEMON_ROM", ROOT / "Pokemon Fire Red.gba"))


def _mgba_available() -> bool:
    try:
        import mgba.core  # noqa: F401
    except Exception:
        return False
    return True


def pytest_collection_modifyitems(config, items):
    reason = None
    if not _rom_path().is_file():
        reason = f"ROM not found at {_rom_path()} (set POKEMON_ROM)"
    elif not _mgba_available():
        reason = "mGBA bindings not importable (run tools/build_mgba.sh)"
    if reason:
        skip = pytest.mark.skip(reason=reason)
        for item in items:
            if "rom" in item.keywords:
                item.add_marker(skip)


@pytest.fixture(scope="session")
def rom_path() -> Path:
    return _rom_path()


@pytest.fixture(scope="session")
def fixtures_dir() -> Path:
    return FIXTURES
