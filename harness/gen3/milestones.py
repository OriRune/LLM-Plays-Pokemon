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

Conditions (WP5.4: the bench's battles and errands)
---------------------------------------------------
A story milestone is true of the game; a *condition* is true of a trial: it compares what RAM says
now with what it said at the start of the trial, so it is never true in a start state. The tracker
computes conditions only when told which ones a scenario needs (``MilestoneTracker.watch``; the loop
calls it through the adapter's ``watch_milestones``), so a normal run never reaches one: a milestone
starts a reflection and writes a checkpoint, and an unasked-for "battle ended" must not. Once
reached a condition latches like a milestone and is logged, saved and replayed as one.

=====================  ==========================================================================
battle_ended           a battle that was running at the start, or began after it, has ended
                       (``gMain.inBattle`` cleared), whatever the outcome
battle_won             it ended with ``gBattleOutcome`` won (1) or caught (7): the foe was beaten
                       either way. A catch also gives ``battle_caught``
battle_caught          it ended with the foe caught (7)
caught                 a Pokémon was caught in any battle of the trial, not only the first: for a test
                       that may fight a few battles before it tries a ball. True on the first reading in
                       a battle where ``GAME_STAT_POKEMON_CAPTURES`` is above its last reading (the game
                       counts the catch as the ball holds, before "Gotcha!", the Pokédex page and the
                       nickname question; ``gBattleOutcome`` is set to caught (7) only after the nickname
                       is answered), or when a battle ends caught (7), whichever comes first. A failed
                       ball changes neither. Never for the old man's or the Pokédude's demonstration
                       (``mode.is_demonstration``; the game counts no capture there, and its caught
                       outcome is ignored). A Safari Ball catch is not counted by the game, so it is seen
                       only at the battle's end. Until Dec 7, 2026 only the battle's end counted, so a
                       catch on a trial's last turn, still at the nickname question, was scored as
                       not caught
caught_new             ``caught``, and the Pokémon caught is of a species that was neither in the party nor in
                       the PC boxes at the start of the trial (WP5.10: the catch bench pinned to "Catch a new
                       pokemon"). Judged on the same reading as ``caught``; the species is the wild foe's
                       (``gBattleMons``, the opponent's side, as last read in the battle: ``GameNow.foe``), and the
                       start's species are read once when the condition is watched (``owned.owned_species``, given
                       to the tracker by the adapter: ``MilestoneTracker.set_owned``). Without that set it never
                       latches. ``caught_species`` keeps the species of every catch the tracker saw
battle_ran             the player ended it with no winner: ran (4), or by a move of its own (5 with
                       the player's Pokémon as the move's user: Teleport, or a Roar or Whirlwind that
                       blew the wild Pokémon away; see ``reader.OUTCOME_5``)
battle_fled            the foe ended it with no winner: it fled (6), or by a move of its own (5 with
                       the foe as the move's user: it used Teleport, or its Roar or Whirlwind blew
                       the player's Pokémon out). Before WP2.23 every outcome 5 counted as battle_ran
battle_lost            it ended lost (2), drawn (3) or forfeited (9). A fail condition
whited_out             every Pokémon in the party is at 0 HP, in battle or in the field (fires at
                       the last faint, before the battle's end). A fail condition
fainted                more party members are at 0 HP than at the start (any one fainted)
healed                 every Pokémon in the party is at full HP, and at the start one was not
cured                  no Pokémon in the party has a status condition (poison, paralysis, sleep,
                       burn, freeze), at the start one had, and no more are at 0 HP than at the
                       start (fainting clears a status too)
left_place             the map is not the start map
entered:<MAP_CONST>    the map is ``<MAP_CONST>`` (pret constant: ``entered:MAP_ROUTE2``), and the
                       trial did not start there or has left it since
entered_now:<MAP>      a reading of this trial is on ``<MAP>`` and the reading before it was not (a
                       transition into the map seen by this trial: starting there does not count, leaving
                       and coming back does). Trial-only: a resumed save never hands it over as reached
                       (``TRIAL_ONLY``), so a save made inside a bench trial that had entered the map still
                       scores a re-entry, which ``entered:`` (latched as reached before, so never new) does not
                       (WP5.7)
on_grass               a reading after which the player stands on tall grass on another tile than the
                       reading before (a step, a jump, a warp) on any map: the player object's own record
                       of its tile (``tilemap.player_on_tall_grass``). The adapter judges every settled
                       press of an act, a walk's steps and detours and auto-advance included, so grass
                       crossed in the middle of a long walk counts and the condition belongs to the act
                       (the turn) that took the player there. Turning on the spot does not count; a start
                       on grass counts at the first step onto grass after it. Trial-only (WP5.7)
item_gone:<ITEM>       the bag holds fewer of ``<ITEM>`` (its name as the game prints it; case,
                       spaces and underscores ignored: ``item_gone:POTION``) than at the start
item_gained:<ITEM>     the bag holds more of ``<ITEM>`` than at the start (named as for ``item_gone``:
                       ``item_gained:HM01``). For both, a TM or HM may be named by its number alone: the bag
                       lists it with its move (``HM01 Cut``), and ``HM01`` counts that entry
level_up:<SPECIES>    a party member of ``<SPECIES>`` (its name as the game prints it, compared like
                       an item's: ``level_up:MAGIKARP``) is at a higher level than the highest of
                       that species at the start. Never true when the species was not in the party
                       at the start (a new member is not a level gained). An evolution changes the
                       species name, so it ends the condition's reach: judge before it can happen
=====================  ==========================================================================

Only the first battle's end is judged (``caught`` aside): the battle conditions latch at the first end seen, with its
outcome, so a later battle never adds another outcome. ``gBattleOutcome`` is read on the reading
where ``inBattle`` clears; the game sets it before that and keeps it until the next battle starts.
The start ("baseline") is the reading the tracker is reset with when it carries one (a scenario's
start state), else the first reading after the reset (a trial resumed from a checkpoint: its first
``observe``). A party slot caught mid-update gives no HP for that reading (``healed`` and
``whited_out`` wait for the next one).
"""
from __future__ import annotations

import functools
from dataclasses import dataclass, field
from typing import Iterable, Mapping

from harness.gen3.mode import DEMONSTRATION_TYPES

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


CONDITIONS = (
    "battle_ended",
    "battle_won",
    "battle_caught",
    "caught",
    "caught_new",
    "battle_ran",
    "battle_fled",
    "battle_lost",
    "whited_out",
    "fainted",
    "healed",
    "cured",
    "left_place",
    "on_grass",
)
"""Trial conditions without a parameter, in the order they are reported."""

PARAM_CONDITIONS = ("entered:", "entered_now:", "item_gone:", "item_gained:", "level_up:")
"""Prefixes of the conditions that take a parameter."""

TRIAL_ONLY = ("on_grass", "entered_now:")
"""Conditions that belong to the trial that saw them (WP5.7): never latched as at the start of a trial resumed
from a save (``is_trial_only``), so an inherited name cannot hide a new one."""


def is_trial_only(name: str) -> bool:
    """A condition a resumed trial never inherits as reached (``TRIAL_ONLY``)."""
    return name == "on_grass" or (name.startswith("entered_now:") and len(name) > len("entered_now:"))

_OUTCOME_CONDITIONS = {
    "won": ("battle_won",),
    "caught": ("battle_won", "battle_caught"),
    "ran": ("battle_ran",),
    "teleported": ("battle_ran",),
    "mon blown away": ("battle_ran",),
    "mon fled": ("battle_fled",),
    "mon teleported": ("battle_fled",),
    "blown away": ("battle_fled",),
    "lost": ("battle_lost",),
    "drew": ("battle_lost",),
    "forfeited": ("battle_lost",),
}
"""``Reader.last_battle_outcome`` names -> the conditions a battle ending so gives besides
``battle_ended``. An outcome not listed (none, no safari balls) gives only ``battle_ended``."""

_BATTLE_CONDITIONS = frozenset({"battle_ended"} | {c for cs in _OUTCOME_CONDITIONS.values() for c in cs})


def is_condition(name: str) -> bool:
    """A trial condition (see the module docstring), not a story milestone."""
    return name in CONDITIONS or any(name.startswith(p) and len(name) > len(p) for p in PARAM_CONDITIONS)


def _item_key(name: str) -> str:
    return " ".join(str(name).replace("_", " ").casefold().split())


def _held(items: Mapping[str, int], key: str) -> int:
    """How many of the item ``key`` (an ``_item_key``) the bag holds; a TM or HM number alone (``hm01``) also
    counts the entry the bag names with its move (``hm01 cut``)."""
    if key in items:
        return items[key]
    if len(key) > 2 and key[:2] in ("tm", "hm") and key[2:].isdigit():
        return sum(n for k, n in items.items() if k.split(" ", 1)[0] == key)
    return 0


@dataclass(frozen=True)
class GameNow:
    """The plain values the conditions compare, read from one frame."""

    map: tuple[int, int]
    map_constant: str | None
    in_battle: bool
    outcome: str
    hp: tuple[tuple[int, int], ...] | None
    """(HP, max HP) of each party member; None when a slot could not be read this frame."""
    items: Mapping[str, int] = field(default_factory=dict)
    """Bag quantity per item (``_item_key`` of its name), all pockets together."""
    levels: tuple[tuple[str, int], ...] = ()
    """(species key (``_item_key`` of its name), level) of each party member that could be read."""
    statused: bool | None = None
    """A party member has a status condition; None when a slot could not be read this frame."""
    captures: int | None = None
    """``GAME_STAT_POKEMON_CAPTURES`` (``Reader.pokemon_captures``); None when not read."""
    grass: bool | None = None
    """The player stands on tall grass (``tilemap.player_on_tall_grass``); None when not read."""
    pos: tuple[int, int] | None = None
    """The player's tile (the save block's position) at this reading."""
    demonstration: bool = False
    """A battle the game plays by itself (``mode.is_demonstration``); only a battle reading says so."""
    foe: str | None = None
    """The wild foe's species (``owned.foe_species``) on a battle reading; None outside one or when not read."""


class Reading(frozenset):
    """What ``current_milestones`` returns: the milestones true now (a frozenset of names, as
    before) and, when the caller gave the party and mode, the ``GameNow`` the conditions are judged
    on, as ``.now``. Everything that treats it as a frozenset of names keeps working."""

    now: GameNow | None

    def __new__(cls, names: Iterable[str] = (), now: GameNow | None = None):
        self = super().__new__(cls, names)
        self.now = now
        return self


def game_now(snapshot, profile, party=None, mode=None, captures: int | None = None,
             grass: bool | None = None, foe: str | None = None) -> GameNow | None:
    """The ``GameNow`` of a snapshot, its party and its mode reading; None without party or mode.
    ``captures`` is ``Reader.pokemon_captures()`` read in the same frame (kept out of the snapshot,
    whose dict is in every turn record's facts and compared by replays); ``foe`` likewise (``owned.foe_species``,
    kept only on a battle reading)."""
    if party is None or mode is None:
        return None
    members = [m for m in party if getattr(m, "state", None) != "empty"]
    hp = None
    statused = None
    if all(getattr(m, "state", None) == "ok" for m in members):
        hp = tuple((int(m.hp), int(m.max_hp)) for m in members
                   if not getattr(m, "is_egg", False))      # WP2.30: an egg never faints nor keeps a party standing
        statused = any(int(getattr(m, "status", 0) or 0) for m in members)
    levels = tuple((_item_key(m.species), int(m.level)) for m in members
                   if getattr(m, "state", None) == "ok" and getattr(m, "species", None))
    items: dict[str, int] = {}
    for stacks in (getattr(snapshot, "bag", None) or {}).values():
        for stack in stacks:
            key = _item_key(stack.name)
            items[key] = items.get(key, 0) + int(stack.quantity)
    debug = getattr(mode, "debug", None) or {}
    in_battle = bool(debug.get("in_battle", getattr(mode, "mode", None) == "battle"))
    return GameNow(
        map=(snapshot.map_group, snapshot.map_num),
        map_constant=profile.map_constant(snapshot.map_group, snapshot.map_num),
        in_battle=in_battle,
        outcome=str(getattr(snapshot, "last_battle_outcome", "none")),
        hp=hp,
        items=items,
        levels=levels,
        statused=statused,
        captures=captures,
        grass=grass,
        pos=(int(snapshot.x), int(snapshot.y)),
        demonstration=bool(int(debug.get("battle_type", 0) or 0) & DEMONSTRATION_TYPES),
        foe=foe if in_battle else None,
    )


def current_milestones(snapshot, profile, party=None, mode=None, captures: int | None = None,
                       grass: bool | None = None, foe: str | None = None) -> Reading:
    """The milestones whose condition holds in this frame. ``snapshot`` is a reader ``Snapshot``.
    With ``party`` (``PartyMon``s) and ``mode`` (a ``ModeState``) the result also carries the
    ``GameNow`` the trial conditions are judged on (with ``captures``, see ``game_now``)."""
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
    return Reading(true, game_now(snapshot, profile, party, mode, captures, grass, foe))


def _rank(name: str) -> tuple[int, int, str]:
    if name in _RANK:
        return (0, _RANK[name], "")
    if name in CONDITIONS:
        return (1, CONDITIONS.index(name), "")
    return (2, 0, name)


class MilestoneTracker:
    """Latching milestones for one trial, and the trial conditions it was asked to watch."""

    def __init__(self) -> None:
        self._at_start: frozenset[str] = frozenset()
        self._reached: list[str] = []
        self._watch: frozenset[str] = frozenset()
        self._base: GameNow | None = None
        self._battle_on = False
        self._battle_judged = False
        self._left_once = False
        self._battle_demo = False
        self._captures: int | None = None
        self._last_map: tuple[int, int] | None = None
        self._last_pos: tuple[int, int] | None = None
        self._owned: frozenset[str] | None = None
        self._foe: str | None = None
        self._caught_species: list[str | None] = []
        self._counted = False           # this battle's catch is already in ``_caught_species``

    def watch(self, names: Iterable[str]) -> None:
        """Judge these conditions from now on (story milestones in ``names`` are ignored: they are
        always computed). ValueError for a name that is neither. Kept across ``reset``."""
        names = [str(n) for n in names]
        unknown = [n for n in names if n not in _RANK and not is_condition(n)]
        if unknown:
            raise ValueError(f"unknown milestone or condition {', '.join(map(repr, unknown))}; known: "
                             f"{', '.join(MILESTONES + CONDITIONS)}, {', '.join(p + '<...>' for p in PARAM_CONDITIONS)}")
        self._watch = frozenset(n for n in names if is_condition(n))

    @property
    def watching(self) -> frozenset[str]:
        return self._watch

    def set_owned(self, species: Iterable[str] | None) -> None:
        """The species in the party and the PC boxes at the trial's start (``caught_new``); None: not known, so
        ``caught_new`` cannot latch. ``reset`` forgets it: the adapter gives it again for the new start."""
        self._owned = None if species is None else frozenset(_item_key(s) for s in species)

    @property
    def owned_at_start(self) -> frozenset[str] | None:
        """``set_owned``'s species (``_item_key`` of each name), or None."""
        return self._owned

    @property
    def caught_species(self) -> tuple[str | None, ...]:
        """The species of each catch the watched ``caught`` saw in this trial (None when no foe was read)."""
        return tuple(self._caught_species)

    def reset(self, current: Iterable[str] = ()) -> None:
        """Start a trial. ``current`` is what is true in the freshly loaded start state; those
        milestones are ``at_start`` and never reported as reached (trial-only conditions excepted:
        ``TRIAL_ONLY``). When it is a ``Reading`` with a ``GameNow``, that is the conditions' start; else the
        next reading that has one is."""
        self._at_start = frozenset(n for n in current if not is_trial_only(n))
        self._reached = []
        self._base = None
        self._battle_on = False
        self._battle_judged = False
        self._left_once = False
        self._battle_demo = False
        self._captures = None
        self._last_map = self._last_pos = None
        self._owned = None
        self._foe = None
        self._caught_species = []
        self._counted = False
        self._take_base(getattr(current, "now", None))

    def _take_base(self, now: GameNow | None) -> None:
        if now is not None and self._base is None:
            self._base = now
            self._battle_on = now.in_battle
            self._battle_demo = now.in_battle and now.demonstration
            self._captures = now.captures
            self._last_map, self._last_pos = now.map, now.pos
            self._foe = now.foe if now.in_battle else None

    def update(self, current: Iterable[str]) -> list[str]:
        """Latch what is true now. Returns the milestones newly reached by this call, in
        canonical order (several can arrive together, such as the starter and ``left_house``
        when a trial starts mid-story and later steps are checked first). Watched conditions are
        judged on ``current.now`` when it is a ``Reading`` that has one."""
        names = set(current)
        now = getattr(current, "now", None)
        if now is not None and self._watch:
            if self._base is None:
                self._take_base(now)
            else:
                names |= self._conditions(now)
        seen = set(self._reached) | self._at_start
        new = sorted((m for m in names if m not in seen), key=_rank)
        self._reached.extend(new)
        return new

    def _conditions(self, now: GameNow) -> set[str]:
        """The watched conditions true at ``now``; latching is ``update``'s job."""
        base = self._base
        true: set[str] = set()
        caught = ended = False
        if now.in_battle:
            if now.foe:
                self._foe = now.foe         # the foe as last read in this battle: the one a ball caught
            self._battle_on = True
            self._battle_demo = self._battle_demo or now.demonstration
            # the game's capture count rose: the ball held (every battle, not only the first). Judged
            # only in battle, where a catch happens; a rise seen outside one (a lost reading) only
            # moves the reference
            if now.captures is not None and self._captures is not None and now.captures > self._captures \
                    and not self._battle_demo:
                caught = True
        elif self._battle_on:
            self._battle_on = False
            if now.outcome == "caught" and not self._battle_demo:   # every battle's end, not only the first
                caught = True
            ended = True
            self._battle_demo = False
            if not self._battle_judged and not _BATTLE_CONDITIONS & set(self._reached):   # the first end only
                self._battle_judged = True
                true.add("battle_ended")
                true.update(_OUTCOME_CONDITIONS.get(now.outcome, ()))
        if caught:
            true.add("caught")
            if not self._counted:       # the count's rise and the battle's end are one catch
                self._caught_species.append(self._foe)
                self._counted = True
            if self._owned is not None and self._foe and _item_key(self._foe) not in self._owned:
                true.add("caught_new")
        if ended:
            self._counted = False
        if not now.in_battle and not self._battle_on:
            self._foe = None
        if now.captures is not None:
            self._captures = now.captures
        if now.hp:
            if all(hp == 0 for hp, _ in now.hp):
                true.add("whited_out")
            if base.hp is not None and sum(hp == 0 for hp, _ in now.hp) > sum(hp == 0 for hp, _ in base.hp):
                true.add("fainted")
            if base.hp is not None and all(hp >= top for hp, top in now.hp) \
                    and not all(hp >= top for hp, top in base.hp):
                true.add("healed")
        if now.statused is False and base.statused and now.hp and base.hp is not None \
                and sum(hp == 0 for hp, _ in now.hp) <= sum(hp == 0 for hp, _ in base.hp):
            true.add("cured")       # a faint also clears a status: that is not a cure
        if now.map != base.map:
            true.add("left_place")
            self._left_once = True
        moved = (now.map, now.pos) != (self._last_map, self._last_pos)
        if moved and now.grass and now.pos is not None:
            true.add("on_grass")
        for name in self._watch:
            if name.startswith("entered_now:"):
                want = name.split(":", 1)[1]
                if now.map_constant == want and self._last_map != now.map:
                    true.add(name)
            elif name.startswith("entered:"):
                want = name.split(":", 1)[1]
                if now.map_constant == want and (base.map_constant != want or self._left_once):
                    true.add(name)
            elif name.startswith("item_gone:"):
                key = _item_key(name.split(":", 1)[1])
                if _held(now.items, key) < _held(base.items, key):
                    true.add(name)
            elif name.startswith("item_gained:"):
                key = _item_key(name.split(":", 1)[1])
                if _held(now.items, key) > _held(base.items, key):
                    true.add(name)
            elif name.startswith("level_up:"):
                key = _item_key(name.split(":", 1)[1])
                before = [lv for sp, lv in base.levels if sp == key]
                if before and any(sp == key and lv > max(before) for sp, lv in now.levels):
                    true.add(name)
        self._last_map, self._last_pos = now.map, now.pos
        return true & self._watch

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
        return tuple(sorted(self._at_start | set(self._reached), key=_rank))
