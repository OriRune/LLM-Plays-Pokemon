"""ROM profiles. One module per supported ROM; ``profile_for`` picks the right one."""
from __future__ import annotations

from .firered_us_v10 import FIRERED_US_V10
from .profile import Profile, RomMismatchError, UnsupportedRomError, RomIdentity
from .rom_names import NamesNotLoaded

try:   # the LeafGreen profile is lab-only for now (WP9.1, on hold): the public export leaves it out
    from .leafgreen_us_v10 import LEAFGREEN_US_V10
except ImportError:
    LEAFGREEN_US_V10 = None

PROFILES: tuple[Profile, ...] = tuple(p for p in (FIRERED_US_V10, LEAFGREEN_US_V10) if p is not None)

__all__ = ["PROFILES", "Profile", "RomMismatchError", "UnsupportedRomError", "FIRERED_US_V10", "LEAFGREEN_US_V10",
           "profile_for", "NamesNotLoaded"]


def profile_for(bridge: RomIdentity) -> Profile:
    """The profile for the bridge's ROM, or UnsupportedRomError naming what was found.

    The profile's name tables are read from that ROM here (WP8.68), once per process, when the bridge
    can read memory."""
    for profile in PROFILES:
        if profile.matches(bridge):
            profile.load_names(bridge)
            return profile
    found = f"game code {bridge.game_code()!r}, revision {bridge.rom_revision()}, SHA-1 {bridge.rom_sha1()}"
    supported = "; ".join(f"{p.name} (game code {p.game_code!r}, revision {p.revision}, SHA-1 {p.rom_sha1})"
                          for p in PROFILES)
    raise UnsupportedRomError(f"unsupported ROM: found {found}. Supported: {supported}")
