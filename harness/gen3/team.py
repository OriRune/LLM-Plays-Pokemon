"""The team shown in the watch window: ``TeamMember`` lines from the party and battle readers (WP8.6).

Built from a ``Facts`` reading, so it follows the same rules the facts block does: the opposing
side appears only while a battle is really running and the battle structures describe it
(``facts.battle`` is None otherwise, so stale data never shows). A party slot caught mid-update
(``bad_checksum``) keeps what it showed the last time it read cleanly. For the people watching
only; nothing here goes into the prompt.
"""
from __future__ import annotations

from harness.core.interfaces import TeamMember
from harness.gen3.facts import Facts
from harness.gen3.icons import icon_index
from harness.gen3.party import Battler, PartyMon, STATE_BAD_CHECKSUM, STATE_EMPTY, STATE_OK


def _name(species: str | None, nickname: str | None) -> str:
    if nickname and (species is None or nickname.casefold() != species.casefold()):
        return nickname
    return species or "?"


def member_of(mon: PartyMon) -> TeamMember | None:
    """A party Pokémon as a team member; None for a slot that holds nothing usable."""
    if mon.state != STATE_OK or mon.species_id is None:
        return None
    if mon.is_egg:
        return TeamMember("Egg", 0, 0, 0, (), False, str(icon_index(mon.species_id, mon.personality, True)))
    return TeamMember(
        name=_name(mon.species, mon.nickname),
        level=mon.level,
        hp=mon.hp,
        hp_max=mon.max_hp,
        status=tuple(mon.status_names),
        fainted=mon.hp == 0,
        icon_key=str(icon_index(mon.species_id, mon.personality)),
    )


def opponent_of(b: Battler) -> TeamMember:
    return TeamMember(
        name=b.species,
        level=b.level,
        hp=b.hp,
        hp_max=b.max_hp,
        status=tuple(b.status_names),
        fainted=b.hp == 0,
        icon_key=str(icon_index(b.species_id, b.personality, b.is_egg)),
    )


class TeamTracker:
    """Turns facts into ``(team, opposing)`` and remembers the last clean reading of each slot."""

    def __init__(self) -> None:
        self._last: dict[int, TeamMember] = {}

    def reset(self) -> None:
        self._last = {}

    def update(self, facts: Facts) -> tuple[tuple[TeamMember, ...], tuple[TeamMember, ...]]:
        team: list[TeamMember] = []
        seen: set[int] = set()
        for mon in facts.party:
            seen.add(mon.slot)
            if mon.state == STATE_BAD_CHECKSUM:
                kept = self._last.get(mon.slot)
                if kept is not None:
                    team.append(kept)
                continue
            member = None if mon.state == STATE_EMPTY else member_of(mon)
            if member is None:
                self._last.pop(mon.slot, None)
                continue
            self._last[mon.slot] = member
            team.append(member)
        for slot in [s for s in self._last if s not in seen]:
            del self._last[slot]
        opposing: tuple[TeamMember, ...] = ()
        if facts.battle is not None:
            opposing = tuple(opponent_of(b) for b in facts.battle.opponents if not b.absent)
        return tuple(team), opposing
