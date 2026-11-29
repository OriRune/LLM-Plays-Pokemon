"""The core/adapter boundary, enforced.

- harness.core imports nothing from harness.gen3 or harness.emu.
- harness.gen3 and harness.emu import nothing from harness.core except interfaces.
- harness.emu imports nothing from harness.gen3.
"""
import ast
from pathlib import Path

HARNESS = Path(__file__).resolve().parent.parent / "harness"


def _imports(path: Path) -> set[str]:
    package = ".".join(path.relative_to(HARNESS.parent).with_suffix("").parts[:-1])
    found = set()
    for node in ast.walk(ast.parse(path.read_text(), filename=str(path))):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                parts = package.split(".")
                parts = parts[: len(parts) - (node.level - 1)]
                base = ".".join(parts + ([node.module] if node.module else []))
            found.add(base)
            found.update(f"{base}.{alias.name}" for alias in node.names)
    return found


def _violations(subpackage: str, forbidden) -> list[str]:
    bad = []
    for path in sorted((HARNESS / subpackage).rglob("*.py")):
        for name in sorted(_imports(path)):
            if forbidden(name):
                bad.append(f"{path.relative_to(HARNESS.parent)} imports {name}")
    return bad


def _is(name: str, prefix: str) -> bool:
    return name == prefix or name.startswith(prefix + ".")


def test_core_knows_no_game_or_emulator():
    assert not _violations("core", lambda n: _is(n, "harness.gen3") or _is(n, "harness.emu") or _is(n, "mgba"))


def _core_other_than_interfaces(name: str) -> bool:
    return _is(name, "harness.core") and name != "harness.core" and not _is(name, "harness.core.interfaces")


def test_adapter_uses_only_core_interfaces():
    assert not _violations("gen3", _core_other_than_interfaces)


def test_adapter_reaches_the_emulator_only_through_the_bridge():
    assert not _violations("gen3", lambda n: _is(n, "mgba") or _is(n, "harness.emu"))


def test_bridge_knows_no_game_and_no_core_internals():
    assert not _violations("emu", lambda n: _is(n, "harness.gen3") or _core_other_than_interfaces(n))


def test_core_knows_no_window():
    assert not _violations("core", lambda n: _is(n, "pygame") or _is(n, "harness.live"))


def test_the_watch_window_knows_no_game_and_no_emulator():
    assert not _violations("live", lambda n: _is(n, "harness.gen3") or _is(n, "harness.emu") or _is(n, "mgba"))


def _pygame_side(name: str) -> bool:
    return _is(name, "pygame") or name in ("harness.live.render", "harness.live.window", "harness.live.viewer")


def test_the_runs_side_of_watching_never_imports_pygame():
    """Only the window process (and the viewer) may import pygame: the run's own process must not."""
    bad = []
    for name in ("protocol.py", "session.py", "state.py", "__init__.py"):
        bad += [f"live/{name} imports {n}" for n in _imports(HARNESS / "live" / name) if _pygame_side(n)]
    # child.py starts the window from inside its function; at module level it must stay free of pygame
    child = HARNESS / "live" / "child.py"
    for node in ast.parse(child.read_text()).body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""] + [f"{node.module}.{a.name}" for a in node.names]
            bad += [f"live/child.py imports {n} at module level" for n in names if _pygame_side(n)]
    assert not bad


def test_the_wrapper_bridge_imports_only_core_interfaces_and_pillow():
    assert not _violations("emu", lambda n: _is(n, "pygame") or _is(n, "harness.live"))
