"""ROM profiles. One module per supported ROM; ``profile_for`` picks the right one."""
from __future__ import annotations

from .firered_us_v10 import FIRERED_US_V10
from .leafgreen_us_v10 import LEAFGREEN_US_V10
from .profile import Profile, RomMismatchError, UnsupportedRomError, RomIdentity

PROFILES: tuple[Profile, ...] = (FIRERED_US_V10, LEAFGREEN_US_V10)

__all__ = ["PROFILES", "Profile", "RomMismatchError", "UnsupportedRomError", "FIRERED_US_V10", "LEAFGREEN_US_V10",
           "profile_for"]


def profile_for(bridge: RomIdentity) -> Profile:
    """The profile for the bridge's ROM, or UnsupportedRomError naming what was found."""
    for profile in PROFILES:
        if profile.matches(bridge):
            return profile
    found = f"game code {bridge.game_code()!r}, revision {bridge.rom_revision()}, SHA-1 {bridge.rom_sha1()}"
    supported = "; ".join(f"{p.name} (game code {p.game_code!r}, revision {p.revision}, SHA-1 {p.rom_sha1})"
                          for p in PROFILES)
    raise UnsupportedRomError(f"unsupported ROM: found {found}. Supported: {supported}")
