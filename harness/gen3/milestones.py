"""Milestones: what is true of the game right now, and the latch that makes it a trial result.

Two layers, kept apart on purpose:

- ``current_milestones(snapshot, profile)`` is stateless: the milestones whose condition holds in
  this very frame, from RAM only (never from anything the model said).
- ``MilestoneTracker`` latches: once a milestone has been seen true during a trial it stays
  reached, and ``update`` returns the ones newly reached by that call, in the canonical order
  below. ``reset`` is called when a scenario's state has just been loaded: milestones already
  true there are recorded as ``at_start`` and are *not* "reached during this trial". Scoring uses
  ``reached``; ``at_start`` exists so a result can say which ones the scenario handed over.

Signals (each verified in the emulator, see AGENTS.md "Story progress"):

=====================  ==========================================================================
left_house             the current map is a known map other than the player's house (1F, 2F),
                       by pret constants ``MAP_PALLET_TOWN_PLAYERS_HOUSE_1F`` / ``_2F``. The
                       house's only door leads to Pallet Town, so from the bedroom this is the
                       frame the map becomes Pallet Town (outdoors); downstairs is not enough.
                       A trial that starts in Oak's lab has left the house.
starter_obtained       ``FLAG_SYS_POKEMON_GET``, set on the frame the starter joins the party
rival_battle_done      ``FLAG_BEAT_RIVAL_IN_OAKS_LAB``, set after the first rival battle, won or
                       lost, once the rival has left (that battle cannot be failed)
reached_viridian_city  the current map is Viridian City or one of its buildings (every
                       ``MAP_VIRIDIAN_CITY*`` constant); or a later step is already true
parcel_obtained        ``VAR_MAP_SCENE_VIRIDIAN_CITY_MART`` >= 1, set on the frame the parcel
                       enters the bag; stays true after Oak takes it
pokedex_obtained       ``FLAG_SYS_POKEDEX_GET``
reached_pewter_city    the current map is Pewter City or a building in it (``MAP_PEWTER_CITY*``);
                       or the Boulder Badge is already held
boulder_badge          ``FLAG_BADGE01_GET``
=====================  ==========================================================================

"Or a later step is already true" (Viridian, Pewter) matters only for start states and loaded
checkpoints: those map tests are about where the player is *now*, and a state that begins later in
the story has to count the earlier places as visited.
"""
from __future__ import annotations

import functools
from typing import Iterable

MILESTONES = (
    "left_house",
    "starter_obtained",
    "rival_battle_done",
    "reached_viridian_city",
    "parcel_obtained",
    "pokedex_obtained",
    "reached_pewter_city",
    "boulder_badge",
)
"""Canonical order: the order the story normally reaches them in."""

_RANK = {name: i for i, name in enumerate(MILESTONES)}


@functools.lru_cache(maxsize=8)
def _map_sets(profile) -> tuple[frozenset, frozenset, frozenset, frozenset]:
    """(the player's house, every known map, Viridian City and its buildings, Pewter City and its
    buildings) as sets of (group, number), from the profile's map table by constant name."""
    house, viridian, pewter = set(), set(), set()
    for ident, entry in profile.maps.items():
        constant = entry[0]
        if constant in ("MAP_PALLET_TOWN_PLAYERS_HOUSE_1F", "MAP_PALLET_TOWN_PLAYERS_HOUSE_2F"):
            house.add(ident)
        elif constant.startswith("MAP_VIRIDIAN_CITY"):
            viridian.add(ident)
        elif constant.startswith("MAP_PEWTER_CITY"):
            pewter.add(ident)
    if len(house) != 2 or not (viridian and pewter):
        raise KeyError(f"{profile.name} lacks the player's house, Viridian City or Pewter City map constants")
    return frozenset(house), frozenset(profile.maps), frozenset(viridian), frozenset(pewter)


def current_milestones(snapshot, profile) -> frozenset[str]:
    """The milestones whose condition holds in this frame. ``snapshot`` is a reader ``Snapshot``."""
    house, known, viridian, pewter = _map_sets(profile)
    here = (snapshot.map_group, snapshot.map_num)
    story = snapshot.story
    badge = bool(snapshot.badges[0])
    pewter_now = here in pewter or badge
    viridian_now = here in viridian or story.parcel_obtained or story.has_pokedex or pewter_now
    true = set()
    if here in known and here not in house:
        true.add("left_house")
    if story.starter_chosen:
        true.add("starter_obtained")
    if story.rival_battle_done:
        true.add("rival_battle_done")
    if viridian_now:
        true.add("reached_viridian_city")
    if story.parcel_obtained:
        true.add("parcel_obtained")
    if story.has_pokedex:
        true.add("pokedex_obtained")
    if pewter_now:
        true.add("reached_pewter_city")
    if badge:
        true.add("boulder_badge")
    return frozenset(true)


class MilestoneTracker:
    """Latching milestones for one trial."""

    def __init__(self) -> None:
        self._at_start: frozenset[str] = frozenset()
        self._reached: list[str] = []

    def reset(self, current: Iterable[str] = ()) -> None:
        """Start a trial. ``current`` is what is true in the freshly loaded start state; those
        milestones are ``at_start`` and never reported as reached."""
        self._at_start = frozenset(current)
        self._reached = []

    def update(self, current: Iterable[str]) -> list[str]:
        """Latch what is true now. Returns the milestones newly reached by this call, in
        canonical order (several can arrive together, such as the starter and ``left_house``
        when a trial starts mid-story and later steps are checked first)."""
        seen = set(self._reached) | self._at_start
        new = sorted((m for m in set(current) if m not in seen), key=lambda m: _RANK.get(m, len(_RANK)))
        self._reached.extend(new)
        return new

    @property
    def reached(self) -> tuple[str, ...]:
        """Milestones reached during this trial, in the order reached (not ``at_start``)."""
        return tuple(self._reached)

    @property
    def at_start(self) -> frozenset[str]:
        """Milestones already true in the start state."""
        return self._at_start

    def is_reached(self, name: str) -> bool:
        """Reached during the trial. A milestone true at the start is not reached."""
        return name in self._reached

    def all_true(self) -> tuple[str, ...]:
        """At start or reached, in canonical order: where the run stands in the story."""
        return tuple(sorted(self._at_start | set(self._reached), key=lambda m: _RANK.get(m, len(_RANK))))
