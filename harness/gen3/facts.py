"""The facts block, the progress tokens and the state fingerprint (WP2.6).

``read_facts(bridge, profile)`` combines the three readers (save blocks, party and battle
structures, game mode) into one frozen ``Facts``. It only reads memory and never steps the
emulator, so everything in it describes one frame. The adapter calls it from ``observe()``,
and ``fingerprint(facts, frame)`` from ``fingerprint()``.

The facts text is for models of 2B to 9B parameters: short (about 200 tokens), the same
layout every turn (fixed order, fixed labels, a fixed marker where something is empty), and
only things that are true in plain words. Layout::

    Name: RED
    Location: Pallet Town
    Position: x=6, y=8, facing down
    Mode: free to move
    [in a battle only:]
    Opponent (wild): Rattata Lv 3, HP 60%
    Your active Pokémon: Charmander (party member 1, below)   (the whole line when they differ)
    Party:                         (or "Party: none")
    1. Charmander Lv 6, HP 22/22, Scratch 35/35, Growl 40/40
    Badges: 0
    Money: 3000
    Bag: ITEMS: Potion x3; POKé BALLS: Poké Ball x5   (by pocket; or "Bag: none")
    Has Pokédex: no
    Has a Pokémon: yes

A party member with a status condition has its age in the condition's parentheses, as the adapter shows
the block (WP2.18; ``facts_text`` with ``conditions.StatusClock``): ``2. Wartortle Lv 30, HP 84/86, paralysis
(since 5 turns ago), ...``, ``since at least N turns ago`` when the start was not seen. Only the age: never
what the condition does or how it ends. ``Facts.text`` from ``read_facts`` has no ages (no clock here).

``Name`` is the player's name (``SaveBlock2.playerName``), read on every call, so a renamed player
shows the new one (WP7.13: a model did not know that it was RED, or that "Player's House" was its
own). The player's own house is "your house" in every label (``place_label``).

The two battle lines are the only conditional ones, and only while the mode reader says a
battle is running; they say "not available yet" until the battle structures describe that
battle (see ``_battle_for``). The party is always listed in its own order. While the battle's party menu is
open the game keeps ``gPlayerParty`` in the menu's order (the one in battle first); the list
undoes that (``party.read_party_in_order``) and one more line under it gives the menu's order
when it differs: ``The Pokémon menu on screen lists them in another order: Weedle (in battle),
Charmeleon, Caterpie, Pikachu.``

Things the reader output taught this module (AGENTS.md, "Findings so far"):

- ``SaveBlock1.pos`` jumps to the destination tile when a step starts. Facts are normally read
  when the game is idle; if one is read mid-step the position line says it is the tile being
  walked to.
- A party slot can be caught mid-update (``bad_checksum``). The block says "unreadable just
  now" for that slot and sets ``retry_advised``; this module cannot step the emulator, so the
  caller re-reads a frame later. Experience and level tokens are left out of ``progress`` while
  any slot is unreadable, so a partial total never looks like progress.
- Battle structures are stale after a battle (not zeroed). They are shown only in battle mode,
  and only when each battler's personality matches the party Pokémon it came from.
- On a lag frame (RAM half-written) the progress set is empty and ``retry_advised`` is set.
- The encryption key changes when the save blocks move; the reader decodes money and the bag
  before comparing, and the progress tokens use its signature.
"""
from __future__ import annotations

import hashlib
import json
import struct
import textwrap
from dataclasses import dataclass, field
from typing import Any, Mapping

from PIL import Image

from harness.gen3.milestones import MILESTONES, Reading, current_milestones
from harness.gen3.owned import foe_species
from harness.gen3.mode import (BATTLE, OVERWORLD, ModeState, before_world, forget_move_pp, in_quest_log, quest_log_mode,
                               read_mode)
from harness.gen3.profiles import profile_for
from harness.gen3.party import (BattleState, PartyMon, STATE_BAD_CHECKSUM, STATE_OK, POKEMON_SIZE,
                                PARTY_SIZE, battler_line, opponent_line, party_line,
                                read_battlers, read_caught_marks, read_party_in_order, switch_chosen)
from harness.gen3.reader import Reader, Snapshot
from harness.gen3.tilemap import player_on_tall_grass, read_tilemap, render_compact

BADGE_NAMES = ("Boulder", "Cascade", "Thunder", "Rainbow", "Soul", "Marsh", "Volcano", "Earth")
# Per pocket, so that no pocket is ever left out: until Dec 1, 2026 the cap was 16 items in all, and a bag
# with 30 kinds in ITEMS named none of its Poké Balls, which a choose (``menu_choice``) picks by name.
MAX_BAG_ITEMS_PER_POCKET = 20
COIN_CASE = 260         # ITEM_COIN_CASE (include/constants/items.h): its bag entry carries the coins held (WP2.28;
                        # SaveBlock1.coins, read decoded by the reader: Terra T3404 to T3418 bought coins blind)

# What the mode reader's detail means for the player, in words that say what is on screen.
_MODE_WORDS = {
    "free": "free to move",
    "walking": "walking, a step is still in progress",
    "dialog": "a dialog box is open",
    "yes_no": "a yes/no question is open",
    "multichoice": "a choice menu is open",
    "start_menu": "the start menu is open",
    "save_dialog": "the save screen is open",
    "party_menu": "the Pokémon menu is open",
    "party_submenu": "a Pokémon submenu is open",
    "party_reorder": "the Pokémon menu is open, choosing where to move a Pokémon",
    "bag": "the bag is open",
    "bag_submenu": "a bag submenu is open",
    "option_menu": "the options menu is open",
    "trainer_card": "the trainer card is open",
    "summary": "a Pokémon summary screen is open",
    "cutscene": "a cutscene is playing",
    "transition": "the screen is changing",
    "unknown": "a screen is open that the harness cannot describe",
    "battle_transition": "a battle is starting or ending",
    "battle_action_menu": "in a battle, choosing an action",
    "battle_move_menu": "in a battle, choosing a move",
    "battle_move_switch": "in a battle, reordering moves",
    "battle_target_menu": "in a battle, choosing a target",
    "battle_yes_no": "in a battle, a yes/no question is open",
    "battle_level_up": "in a battle, a level-up box is open",
    "battle_message": "in a battle, battle text is on screen",
    "battle_busy": "in a battle, the turn is playing out",
    "battle_party_menu": "in a battle, the Pokémon menu is open",
    "battle_bag": "in a battle, the bag is open",
    "forget_move": "choosing a move to forget, to make room for a new one",
    "naming_screen": "the naming screen is open",
    "shop_list": "the shop's list of items for sale is open",
    "quantity": "choosing a quantity",
    "pokedex": "a Pokédex page is open",
    "trainer_approach": "a trainer saw you and is walking over to you",
    "evolution": "a Pokémon is evolving",
    "pc_menu": "the PC's menu is open",
    "pc_item_storage": "the PC's item storage menu is open",
    "pc_items": "the list of items stored in the PC is open",
    "pc_item_submenu": "a submenu for an item stored in the PC is open",
    "pc_storage_menu": "the PC's Pokémon storage menu is open",
    "pc_box": "the PC's Pokémon storage boxes are open",
    "pc_box_menu": "a box of choices is open on the PC's Pokémon storage boxes",         # WP2.30
    "pc_which_box": "the PC's Pokémon storage asks which box",
    "town_map": "the town map is open",
    "fly_map": "the Fly map is open: choosing where to fly",
    "tm_case": "the TM Case is open",                                   # WP2.20
    "tm_case_submenu": "a TM's USE / GIVE / EXIT box is open",
    "item_scene": "an item is being used on a Pokémon (or a TM taught)",
    "easy_chat": "a screen for making a phrase from words chosen from lists is open",   # WP2.24
    "easy_chat_yes_no": "a yes/no question is open on the screen for choosing words",
    "pp_move_menu": "choosing the move an item restores or boosts the PP of",   # WP2.27
    "level_up": "a level-up box is open",                                # WP2.29
    "berry_pouch": "the Berry Pouch is open",
    "berry_pouch_submenu": "a berry's box of choices is open",
    "trade": "a trade is under way",
    "egg_hatch": "an egg is hatching",                                   # WP2.30
    "title_screen": "the title screen (or the opening scenes before it) is shown",     # WP7.75
    "main_menu": "the game's main menu is open",
    "quest_log": "the game is replaying earlier moments of your journey",
    "hall_of_fame": "the Hall of Fame is shown",                         # WP7.88
    "credits": "the end credits are rolling",
}


def mode_words(mode: ModeState) -> str:
    """The ``Mode:`` line's words for a reading (``_MODE_WORDS``; a message box in a battle, such as
    a menu's "It won't have any effect.", says it is in a battle)."""
    if mode.mode == BATTLE and mode.detail == "dialog":
        return "in a battle, a message is on screen"
    if mode.detail == "credits" and mode.idle:       # WP7.88
        return "the end credits are over: THE END is on the screen"
    if mode.mode == BATTLE and mode.detail in ("party_submenu", "summary", "pp_move_menu"):
        return "in a battle, " + _MODE_WORDS[mode.detail]
    if mode.detail == "party_reorder" and mode.debug.get("moving"):
        return f"the Pokémon menu is open, choosing where to move {mode.debug['moving']}"
    return _MODE_WORDS.get(mode.detail, "a screen is open that the harness cannot describe")


@dataclass(frozen=True, eq=False)
class Facts:
    """Everything read from RAM for one frame, in the shapes the rest of the harness consumes."""

    text: str
    """The facts block. Does not contain the on-screen text."""
    dialog_text: str | None
    """``ModeState.text`` (dialogs, menus with the cursor, battle text) or None."""
    mode: str
    """``battle``, ``overworld`` or ``other``."""
    location: str
    """Place name for stamping notes, e.g. ``Pallet Town - your house 2F`` (``place_label``)."""
    progress: frozenset[str]
    """Opaque tokens for the stuck detector; see ``_progress_tokens``."""
    mode_state: ModeState
    milestones_now: frozenset[str]
    """Milestones whose condition holds in this frame (not latched; see MilestoneTracker). Empty
    on a lag frame, when RAM may be half-written."""
    retry_advised: bool
    """True when something read mid-update (a party slot, a lag frame) and a re-read one frame
    later could give a better answer. The text and tokens are already safe to use as they are."""
    snapshot: Snapshot = field(repr=False)
    party: tuple[PartyMon, ...] = field(repr=False)
    battle: BattleState | None = field(repr=False)
    """Battle structures, only when a battle is running and they check out; else None."""
    data: dict[str, Any] = field(repr=False, default_factory=dict)
    """The same information as JSON-serialisable data, for the turn log."""
    menu_order: tuple[int, ...] | None = field(repr=False, default=None)
    """While the battle's party menu (or a summary opened from it) is up: the party slot shown
    at each place of the menu (``party.battle_menu_order``). ``party`` is in party order always."""
    switch_chosen: bool = field(repr=False, default=False)
    """While ``battle`` is set: the player chose POKéMON in the action menu this turn, so a switch
    made now uses the turn (``party.switch_chosen``). False otherwise."""
    part: str | None = field(repr=False, default=None)
    """The part of a place of several parts the player stands in (``south part``; ``parts.py``, WP7.43), set
    by the adapter after reading (``read_facts`` knows no memory); None for a place of one part. The
    facts block's Location line and the feedback's "entered X" say it (``place``)."""

    @property
    def place(self) -> str:
        """``location`` with the part: ``Mt. Moon - B2F (south part)``."""
        return f"{self.location} ({self.part})" if self.part else self.location


# --------------------------------------------------------------------------------------
# Reading
# --------------------------------------------------------------------------------------


def read_facts(bridge, profile) -> Facts:
    """Read the game now and assemble the facts. Read-only: never steps the emulator."""
    mode = read_mode(bridge, profile)
    if mode.mode != BATTLE and in_quest_log(bridge, profile):     # WP7.75: "Previously on your quest"
        mode = quest_log_mode(mode)
    mode = forget_move_pp(bridge, profile, mode)                  # WP7.75: each move with its PP
    reader = Reader(bridge, profile)
    snap = reader.snapshot()
    party_list, menu_order = read_party_in_order(bridge, profile)
    party = tuple(party_list)
    battle = _battle_for(bridge, profile, mode, party)

    here = f"{snap.map_group}.{snap.map_num}"
    intro, named = before_world(bridge, profile)
    # WP7.75: the quest log's replay after Continue swaps a copy of earlier moments into the save blocks, so its
    # place, party and bag are not the player's: read as before the world (no story, no place, no party)
    replay = not intro and mode.detail == "quest_log"
    # WP7.88: the end credits' scenery scenes warp the save block to real maps (Terra T32155 to T32216 read "entered
    # Viridian City", "Lavender Town", ...): read as before the world too, so no place, story or memory comes of them
    credits = not intro and mode.detail == "credits" and bool(mode.debug.get("scenery"))
    intro = intro or replay or credits
    location = (BEFORE_WORLD_LOCATIONS.get(mode.detail, INTRO_LOCATION) if intro
                else place_label(profile.map_name(snap.map_group, snap.map_num)))
    unreadable = [m for m in party if m.state == STATE_BAD_CHECKSUM]
    lag = bool(mode.debug.get("lag"))
    retry = bool(unreadable) or lag
    milestones_now = frozenset() if lag else current_milestones(
        snap, profile, party, mode, captures=reader.pokemon_captures(),
        grass=player_on_tall_grass(bridge, profile, (snap.x, snap.y)),
        foe=foe_species(bridge, profile) if mode.mode == BATTLE else None)
    if intro and not lag:   # no story yet; the GameNow stays, so a trial condition can take its start here
        milestones_now = Reading((), milestones_now.now)

    safari = None if intro else read_safari(bridge, profile, reader)
    travel = None if intro or mode.mode == BATTLE else read_travel(bridge, profile, reader)
    text = _intro_text(snap, mode, named) if intro else _facts_text(snap, mode, location, party, battle, menu_order,
                                                                    safari=safari, travel=travel)
    # On a lag frame the main loop is mid-iteration and the save blocks may be half-copied (seen:
    # one frame at battle start where the flag count, bag and var hashes all flickered), so no
    # token is trusted. The caller settles on non-lag frames, so this does not hide real progress.
    progress = frozenset() if lag else _progress_tokens(snap, here, party, milestones_now)
    data = _facts_data(snap, mode, location, party, battle, milestones_now, retry, progress, menu_order)
    if intro:
        data["intro"] = True
    if replay:
        data["replay"] = True
    if credits:
        data["credits"] = True
    if safari is not None:
        data["safari"] = safari
    if travel:
        data["travel"] = travel
    return Facts(text=text, dialog_text=mode.text, mode=mode.mode, location=location, progress=progress,
                 mode_state=mode, milestones_now=milestones_now, retry_advised=retry,
                 snapshot=snap, party=party, battle=battle, data=data, menu_order=menu_order,
                 switch_chosen=battle is not None and switch_chosen(bridge, profile, battle.player))


TRAVEL_WORDS = {"surfing": "surfing (each direction press moves one tile over the water)",
                "bicycle": "riding the bicycle (each direction press moves one tile)"}
SLOPE_TRAVEL_WORDS = ("riding the bicycle on a slope (it rolls down whenever no direction but DOWN is held; a press "
                      "of UP rides up it until something stops the climb, LEFT or RIGHT moves one tile)")
"""The travel line while the bicycle stands on a Cycling Road slope (WP7.63), where a press is not one tile."""
STRENGTH_WORDS = ("Strength: in use on this map (a press toward a boulder pushes it one tile, "
                  "when the tile past it is free; you stay where you are, so the next press that way steps into the tile it "
                  "left, and the one after pushes it again)")
# "you stay where you are" (Dec 15, 2026, from the Qwen 4 game's coach notes: the model planned pushes as if it
# stepped into the tile the boulder left): pret's PushBoulder moves the boulder only; the result line has said
# "and you stayed at (9,19)" since item 126. The clause on the next presses was wrong on Dec 15 ("the next press
# toward it pushes it again") and corrected on Dec 16: pushes alternate with steps (T20271, T20411).


STRENGTH_OFF_WORDS = "Strength: not in use on this map (a press toward a boulder does not move it until it is used)"
"""WP7.77: while the player knows Strength and has seen a boulder on this map (``adapter``): every map load clears the
game's flag, and after each return to Victory Road nothing said so until a boulder blocked a press."""


def read_travel(bridge, profile, reader: Reader) -> dict[str, Any] | None:
    """How the player moves now (WP7.61), or None on foot with Strength not in use: ``way`` "surfing"
    (``PLAYER_AVATAR_FLAG_SURFING``) or "bicycle" (``PLAYER_AVATAR_FLAG_MACH_BIKE`` / ``_ACRO_BIKE``) from
    ``gPlayerAvatar.flags``, and ``strength`` when ``FLAG_SYS_USE_STRENGTH`` is set (the game clears it on
    every map load). Until WP7.61 no fact said either, and 44 bicycle or surf moves of two tiles were told as
    ledge jumps."""
    from harness.gen3.tilemap import AVATAR_FLAG_BIKE, AVATAR_FLAG_SURFING, AVATAR_FLAGS
    flags = bridge.read8(profile.symbol("gPlayerAvatar") + AVATAR_FLAGS)
    out: dict[str, Any] = {}
    if flags & AVATAR_FLAG_SURFING:
        out["way"] = "surfing"
    elif flags & AVATAR_FLAG_BIKE:
        out["way"] = "bicycle"
        from harness.gen3.mode import PULL_DOWN_BEHAVIORS
        from harness.gen3.tilemap import AVATAR_OBJECT_ID, OBJ_CURRENT_BEHAVIOR, OBJECT_EVENT_SIZE
        me = bridge.read8(profile.symbol("gPlayerAvatar") + AVATAR_OBJECT_ID)
        if bridge.read8(profile.symbol("gObjectEvents") + me * OBJECT_EVENT_SIZE + OBJ_CURRENT_BEHAVIOR) \
                in PULL_DOWN_BEHAVIORS:
            out["slope"] = True          # WP7.63: on a Cycling Road slope a press is no single tile
    try:
        if reader.flag("FLAG_SYS_USE_STRENGTH"):
            out["strength"] = True
    except (KeyError, ValueError):
        pass
    return out or None


def travel_lines(travel: Mapping[str, Any]) -> list[str]:
    """The facts lines for ``read_travel``: "Travel: surfing (...)", "Strength: in use on this map (...)"."""
    out = []
    if travel.get("way") == "bicycle" and travel.get("slope"):
        out.append(f"Travel: {SLOPE_TRAVEL_WORDS}")
    elif travel.get("way") in TRAVEL_WORDS:
        out.append(f"Travel: {TRAVEL_WORDS[travel['way']]}")
    if travel.get("strength"):
        out.append(STRENGTH_WORDS)
    return out


INTRO_LOCATION = "the new game's introduction"
"""The location label while no map is loaded yet (``mode.before_world``: the new-game intro, WP7.40).
Until then the save block's map reads 0.0, which is the Battle Colosseum's number, and the house was
not yet "left", so the label, the milestones and the facts block say neither."""
BEFORE_WORLD_LOCATIONS = {"title_screen": "the title screen", "main_menu": "the game's main menu",
                          "quest_log": "the replay of earlier moments (Previously on your quest)",
                          "credits": "the end credits"}
"""The location label before any map for the title screen and the main menu (WP7.75: after the end credits'
soft reset both read as "the new game's introduction", Terra T14440 to T14442)."""


def _intro_text(snap: Snapshot, mode: ModeState, named: bool) -> str:
    """The facts block before the game world exists (the new-game intro, WP7.40): the name once it is
    chosen (until then the save block holds none, or the random default the naming screen starts from),
    that there is no place yet, and the mode (the CONTROLS and Pikachu pages are pages of text, not a
    dialog box). No position, party, bag or money: there are none yet."""
    words = "a page of text is shown" if mode.debug.get("intro_page") else mode_words(mode)
    where = BEFORE_WORLD_LOCATIONS.get(mode.detail)
    if where is not None:       # WP7.75: no name is shown either: the save block is not loaded yet
        if mode.detail == "quest_log":
            return "\n".join([f"Location: none: this is {where}, not where you are now", f"Mode: {words}"])
        if mode.detail == "credits":       # WP7.88: the places they show are scenery
            return "\n".join([f"Location: none: these are {where}, and the places they show are scenery, not where "
                              "you are", f"Mode: {words}"])
        return "\n".join([f"Location: none: this is {where}, before the game world is loaded", f"Mode: {words}"])
    name = snap.player_name if named and snap.player_name else "(not chosen yet)"
    return "\n".join([f"Name: {name}",
                      "Location: none yet: this is the new game's introduction, before the game world",
                      f"Mode: {words}"])


OWN_HOUSE = "Player's House"
"""The words of the map names of the player's own house (``MAP_PALLET_TOWN_PLAYERS_HOUSE_1F`` and
``_2F``) that the labels replace with ``YOUR_HOUSE`` (WP7.13): the model did not take "Player's House"
for its own (Gemma 4 12B, Nov 29, 2026, turn 38: "his house or mine")."""
YOUR_HOUSE = "your house"


def place_label(map_name: str) -> str:
    """The location label of a map name: ``Pallet Town: Player's House 2F`` -> ``Pallet Town - your
    house 2F``. Also turns a label written before WP7.13 (``Pallet Town - Player's House 2F``, in an
    old exploration memory) into today's; any other text is returned as it is. The rival's house
    keeps its name."""
    return map_name.replace(": ", " - ", 1).replace(OWN_HOUSE, YOUR_HOUSE)


def _battle_for(bridge, profile, mode: ModeState, party: tuple[PartyMon, ...]) -> BattleState | None:
    """The battle structures, or None unless a battle is running and they describe it.

    ``gBattleMons`` keeps the last battle's values until the next battle's setup rewrites them,
    and that setup runs a few frames into the battle. So in battle mode (never in the
    ``battle_transition`` detail, which covers starting and ending) every battler must match
    the Pokémon it came from, by personality: the player's from the party (in party order: see
    ``party.read_party_in_order``; ``gBattlerPartyIndexes`` holds party slots) and the
    opponent's from ``gEnemyParty``, which is filled before the battle screen appears. A stale
    battler would only pass if it were the same individual, whose data is then the same.

    Until WP2.15 the party was read as ``gPlayerParty`` lies in RAM, and while the battle's party
    menu is open the game keeps it in the menu's order, so the player's battler did not match
    and both battle lines said "not available yet" exactly while the player chose a switch."""
    if mode.mode != BATTLE or mode.detail == "battle_transition":
        return None
    state = read_caught_marks(bridge, profile, read_battlers(bridge, profile))
    if not state.battlers:
        return None
    enemy = bridge.read_range(profile.symbol("gEnemyParty"), PARTY_SIZE * POKEMON_SIZE)
    for b in state.battlers:
        if b.absent:
            continue
        if b.side == "player":
            if b.party_slot >= len(party) or party[b.party_slot].personality != b.personality:
                return None
        else:
            if b.party_slot >= PARTY_SIZE:
                return None
            if struct.unpack_from("<I", enemy, b.party_slot * POKEMON_SIZE)[0] != b.personality:
                return None
    return state


# --------------------------------------------------------------------------------------
# The text block
# --------------------------------------------------------------------------------------


def facts_text(facts: Facts, status_ages: Mapping[tuple[int, int], str] | None = None) -> str:
    """The facts block of ``facts`` with the age of each party member's status condition (WP2.18;
    ``conditions.StatusClock.ages``: ``since 312 turns ago`` by (personality, OT id)), as the adapter
    shows it: ``2. Wartortle Lv 21, HP 40/63, paralysis (since 312 turns ago), BUBBLE 20/30, ...``, and the
    same words in the active Pokémon's battle line when it is shown whole. ``facts.text`` itself has no
    ages (``read_facts`` has no clock). Only the age: never what the condition does or how it ends."""
    if facts.data.get("intro"):
        return facts.text
    if not status_ages and not facts.part:
        return facts.text
    return _facts_text(facts.snapshot, facts.mode_state, facts.place, facts.party, facts.battle,
                       facts.menu_order, status_ages, safari=facts.data.get("safari"),
                       travel=facts.data.get("travel"))


def _facts_text(snap: Snapshot, mode: ModeState, location: str, party: tuple[PartyMon, ...],
                battle: BattleState | None, menu_order: tuple[int, ...] | None = None,
                ages: Mapping[tuple[int, int], str] | None = None, safari: Mapping[str, int] | None = None,
                travel: Mapping[str, Any] | None = None) -> str:
    lines = [f"Name: {snap.player_name or '(none)'}", f"Location: {location}"]
    if mode.detail == "walking" and not mode.idle:
        lines.append(f"Position: x={snap.x}, y={snap.y}, facing {snap.facing} "
                     "(the tile being walked to, the step is not finished)")
    else:
        lines.append(f"Position: x={snap.x}, y={snap.y}, facing {snap.facing}")
    if travel and mode.mode != BATTLE:
        lines.extend(travel_lines(travel))
    lines.append(f"Mode: {mode_words(mode)}")

    if mode.mode == BATTLE:
        foes = [b for b in battle.opponents if not b.absent] if battle is not None else []
        ours = [b for b in battle.player if not b.absent] if battle is not None else []
        kind = "trainer" if battle is not None and battle.is_trainer else "wild"
        for b in foes:
            lines.append(opponent_line(b).replace("Opponent:", f"Opponent ({kind}):", 1))
        if not foes:
            lines.append("Opponent: not available yet")
        for b in ours:
            lines.append("Your active Pokémon: " + _active_text(b, party, ages))
        if not ours:
            lines.append("Your active Pokémon: not available yet")

    if party:
        lines.append("Party:")
        lines.extend(f"{m.slot + 1}. {_party_text(m, ages)}" for m in party)
        order_line = _menu_order_text(party, menu_order, battle)
        if order_line:
            lines.append(order_line)
    else:
        lines.append("Party: none")

    lines.append(f"Badges: {_badges_text(snap)}")
    lines.append(f"Money: {snap.money}")
    lines.append(f"Bag: {_bag_text(snap)}")
    if safari is not None:
        lines.append(safari_text(safari))
    lines.append(f"Has Pokédex: {_dex_text(snap)}")
    lines.append(f"Has a Pokémon: {_yes_no(snap.story.starter_chosen)}")
    return "\n".join(lines)


def _dex_text(snap: Snapshot) -> str:
    """``yes (owned 5 kinds, seen 61)`` once the Pokédex is held: the save block's owned and seen flags as the
    Pokédex's table of contents counts them, in its words ("Seen:", "Owned:"; ``reader.dex_counts``; checked
    against that screen on the Luna game's turn-6150 save); ``no`` before (WP7.66: the Luna game spent its last
    Poké Balls on kinds it had caught before while chasing "10 kinds", with the count only on the Pokédex
    screen)."""
    if not snap.story.has_pokedex:
        return "no"
    owned = snap.dex_owned
    return f"yes (owned {owned} {'kind' if owned == 1 else 'kinds'}, seen {snap.dex_seen})"


SAFARI_STEPS = 600
"""Steps a Safari Zone visit starts with (``EnterSafariMode``, src/safari_zone.c), as the start menu's box
counts them: "STEPS 412/600"."""


def read_safari(bridge, profile, reader: Reader) -> dict[str, int] | None:
    """``{"balls": 23, "steps": 412}`` while the game is in Safari mode (``FLAG_SYS_SAFARI_MODE``, set at the
    entrance and cleared when the visit ends), else None (WP2.27). ``gNumSafariBalls`` (u8) and
    ``gSafariZoneStepCounter`` (u16, counted down by ``SafariZoneTakeStep`` on every step; at 0 the visit
    ends) are what the start menu's box shows (``DrawSafariZoneStatsWindow``). Until WP2.27 neither was in
    the facts (the Codex Terra game of Dec 8, 2026, Safari Zone East, T2750 to T2800)."""
    if not reader.flag("FLAG_SYS_SAFARI_MODE"):
        return None
    return {"balls": bridge.read8(profile.symbol("gNumSafariBalls")),
            "steps": bridge.read16(profile.symbol("gSafariZoneStepCounter"))}


def safari_text(safari: Mapping[str, int]) -> str:
    """The facts line of ``read_safari``: ``Safari Zone: 23 Safari Balls left, 412 of 600 steps left.``"""
    balls = safari["balls"]
    return (f"Safari Zone: {balls} Safari Ball{'' if balls == 1 else 's'} left, "
            f"{safari['steps']} of {SAFARI_STEPS} steps left.")


def _active_text(b, party: tuple[PartyMon, ...], ages: Mapping[tuple[int, int], str] | None = None) -> str:
    """The active Pokémon's line. When the party line below says the same (it is the same Pokémon,
    and HP, status and PP agree, as they do once the game has copied them), only the name and its
    place in the party are given, then what the battle adds (stat stages): every fact once. The status
    age (WP2.18) is the party member's: the battler is matched to it by personality and OT id."""
    line = battler_line(b, (ages or {}).get((b.personality, b.ot_id)))
    if b.party_slot < len(party) and party[b.party_slot].usable:
        base = _party_text(party[b.party_slot], ages)
        if line == base or line.startswith(base + ", "):
            name = base.split(" Lv ")[0]
            return f"{name} (party member {b.party_slot + 1}, below){line[len(base):]}"
    return line


def _menu_order_text(party: tuple[PartyMon, ...], menu_order: tuple[int, ...] | None,
                     battle: BattleState | None) -> str | None:
    """One line when the battle's party menu lists the party in another order than the list
    above (the one in battle first: see ``party.battle_menu_order``), else None."""
    if menu_order is None or list(menu_order) == list(range(len(menu_order))):
        return None
    out = set() if battle is None else {b.party_slot for b in battle.player if not b.absent}
    by_slot = {m.slot: m for m in party}
    names = []
    for slot in menu_order:
        mon = by_slot.get(slot)
        if mon is None:
            return None
        name = _party_text(mon).split(" Lv ")[0]
        names.append(f"{name} (in battle)" if slot in out else name)
    return "The Pokémon menu on screen lists them in another order: " + ", ".join(names) + "."


def _party_text(mon: PartyMon, ages: Mapping[tuple[int, int], str] | None = None) -> str:
    if mon.state == STATE_BAD_CHECKSUM:
        return "unreadable just now"
    line = party_line(mon, status_age=(ages or {}).get((mon.personality, mon.ot_id)) if mon.status_names else None)
    if mon.state == STATE_OK and mon.hp == 0:
        line = line.replace(f"HP {mon.hp}/{mon.max_hp}", f"HP 0/{mon.max_hp}, fainted", 1)
    return line


def _badges_text(snap: Snapshot) -> str:
    if not snap.badge_count:
        return "0"
    names = ", ".join(n for n, have in zip(BADGE_NAMES, snap.badges) if have)
    return f"{snap.badge_count} ({names})"


# The bag's pockets as the game names them (sPocketNames, src/strings.c), then the two cases that
# are key items with a screen of their own (the TM CASE and BERRY POUCH items).
POCKET_LABELS = {"Items": "ITEMS", "Key Items": "KEY ITEMS", "Poké Balls": "POKé BALLS",
                 "TM Case": "TM CASE", "Berry Pouch": "BERRY POUCH"}


def _bag_text(snap: Snapshot) -> str:
    """The bag by pocket: ``ITEMS: Potion x3; KEY ITEMS: Teachy TV x1; POKé BALLS: Poké Ball x5``, the
    Coin Case as ``Coin Case x1 (holds 120 coins)``. Pockets with nothing in them are left out; at most ``MAX_BAG_ITEMS_PER_POCKET`` items of each
    pocket, then ``and N more``."""
    groups = []
    for name, pocket in snap.bag.items():
        if not pocket:
            continue
        items = [f"{s.name} x{s.quantity}" + (f" (holds {snap.coins} coins)" if getattr(s, "item_id", None) == COIN_CASE else "")
                 for s in pocket[:MAX_BAG_ITEMS_PER_POCKET]]
        if len(pocket) > len(items):
            items.append(f"and {len(pocket) - len(items)} more")
        groups.append(f"{POCKET_LABELS.get(name, name)}: " + ", ".join(items))
    return "; ".join(groups) or "none"


def _yes_no(value: bool) -> str:
    return "yes" if value else "no"


# --------------------------------------------------------------------------------------
# Progress tokens
# --------------------------------------------------------------------------------------


def _progress_tokens(snap: Snapshot, here: str, party: tuple[PartyMon, ...],
                     milestones_now: frozenset[str]) -> frozenset[str]:
    """Opaque strings; the stuck detector counts a turn as progress when it sees one it has
    never seen in the trial.

    - ``map:G.N`` and ``tile:G.N:x,y``
    - ``milestone:<name>`` for each milestone whose condition holds
    - ``party:N`` (size), ``exp:N`` (total over the party), ``level:<slot>:<level>``
    - the reader's own signature: ``money:N``, ``bag:<hash of ids and decoded quantities>``,
      ``flags:N`` (set non-temporary flags) and ``vars:<hash of story vars>``

    Deliberately absent: HP, PP, status, the raw encryption key, raw bag bytes, play time,
    the facing direction, anything from the battle structures. Experience and levels are left
    out while any party slot is unreadable, since a partial total is not a real change."""
    tokens = {f"map:{here}", f"tile:{here}:{snap.x},{snap.y}", f"party:{snap.party_count}"}
    tokens.update(f"milestone:{m}" for m in milestones_now)
    tokens.update(snap.progress.tokens())
    if all(m.state in (STATE_OK, "empty") for m in party):
        tokens.add(f"exp:{sum(m.experience for m in party if m.usable)}")
        tokens.update(f"level:{m.slot}:{m.level}" for m in party if m.usable)
    return frozenset(tokens)


# --------------------------------------------------------------------------------------
# JSON data for the turn log
# --------------------------------------------------------------------------------------


def _facts_data(snap, mode, location, party, battle, milestones_now, retry, progress,
                menu_order=None) -> dict[str, Any]:
    return {
        "mode": mode.mode,
        "mode_detail": mode.detail,
        "idle": mode.idle,
        "waiting_for": mode.waiting_for,
        "text_printing": mode.text_printing,
        "mode_text": mode.text,
        "location": location,
        "map": [snap.map_group, snap.map_num],
        "x": snap.x,
        "y": snap.y,
        "facing": snap.facing,
        "money": snap.money,
        "badges": snap.badge_count,
        "party": [m.to_json() for m in party],
        "battle": battle.to_json() if battle is not None else None,
        "menu_order": list(menu_order) if menu_order is not None else None,
        "milestones_now": [m for m in MILESTONES if m in milestones_now],
        "retry_advised": retry,
        "progress": sorted(progress),
        "snapshot": json.loads(snap.to_json()),
    }


# --------------------------------------------------------------------------------------
# Fingerprint
# --------------------------------------------------------------------------------------

# Details with nothing stable to hash on screen: a picture of them would only be noise.
_TRANSIENT = frozenset({"free", "walking", "cutscene", "transition", "battle_transition", "battle_busy"})


FRAME_CELL = 16     # pixels per side of one cell of the coarse picture
FRAME_SHIFT = 4     # drop this many low bits of each cell's mean colour (16 levels per channel)


def _digest(data: bytes) -> str:
    return hashlib.blake2b(data, digest_size=6).hexdigest()


def _frame_digest(image) -> str:
    """A digest of the picture that survives idle animation.

    Not a hash of the pixels: a swaying bag, a bobbing party icon or a shimmering badge change
    a few dozen pixels, and the frame at which settling stops varies, so the same screen would
    hash differently between visits. The frame is averaged into ``FRAME_CELL`` square cells
    and each cell's mean colour is coarsened; a cursor or a changed list still moves whole
    cells, while a small sprite moving inside a cell rarely changes it. Measured in
    tests/test_facts.py (which screens stay stable, which do not)."""
    rgb = image.convert("RGB")
    small = rgb.resize((rgb.width // FRAME_CELL, rgb.height // FRAME_CELL), Image.Resampling.BOX)
    return _digest(bytes(v >> FRAME_SHIFT for v in small.tobytes()))


def fingerprint(facts: Facts, frame=None, boulders=()) -> str:
    """A string that is equal on two turns only if the model is in the same situation.

    Always: map, tile, facing, and the mode detail. Then, by what is on screen:

    - text from the mode reader (dialogs, menus with the cursor, battle messages): a digest of
      it, or ``printing`` while it is still being drawn (a half-printed box is not a state);
    - in battle: for each Pokémon on the field its HP, PP, status and level, so spending a turn
      changes it;
    - no text on a screen that is not the overworld or a transient one (bag, summary screen,
      trainer card, unknown screens, level-up box): a coarse digest of ``frame`` (see
      ``_frame_digest``), because nothing else tells them apart. ``frame`` is a PIL image or a callable returning one; it is only
      touched when this case applies.
    - ``boulders``: the tiles of the boulders on the map now (``actions.boulder_tiles``), when there are any, so a
      push changes the situation (WP7.76); nothing is added on a map without them.
    - ``c:``: what a repeated action can have changed for good (WP8.59, ``_changed_state``): the party's experience,
      the bag's contents, the number of species owned and, in the Safari Zone, the balls and steps left. A Safari Ball
      changes none of the rest, so every third ball was told "You have been in this exact situation 3 times recently
      ... Try something different" and the model threw a rock instead, 7 of 7 times (GPT-6.1 Terra, T17485-17597).
    - a menu whose entries the reader cannot list (a question with no cursor in its text: the island harbours' ferry
      list) also gets the picture's digest, since its text is the same on every page (Terra T21657).
    """
    m = facts.mode_state
    s = facts.snapshot
    parts = [f"{s.map_group}.{s.map_num}", f"{s.x},{s.y}", s.facing, m.detail]
    if facts.battle is not None:
        parts.append("b:" + ";".join(
            f"{b.side[0]}{b.battler}:{b.species_id}:L{b.level}:{b.hp}/{b.max_hp}:s{b.status}:"
            + ",".join(str(x.pp) for x in b.moves) for b in facts.battle.battlers))
    if m.text is not None:
        parts.append("t:printing" if m.text_printing else "t:" + _digest(m.text.encode("utf-8")))
    elif m.mode != OVERWORLD and m.detail not in _TRANSIENT and frame is not None:
        image = frame() if callable(frame) else frame
        parts.append("f:" + _frame_digest(image))
    if (m.text is not None and not m.text_printing and m.waiting_for == "menu" and frame is not None
            and not any(line.startswith("> ") for line in m.text.splitlines())):
        parts.append("f:" + _frame_digest(frame() if callable(frame) else frame))
    changed = _changed_state(facts)
    if changed:
        parts.append("c:" + changed)
    if boulders:
        parts.append("o:" + ";".join(f"{x},{y}" for x, y in sorted(boulders)))
    return "|".join(parts)


def _changed_state(facts: Facts) -> str:
    """What an action can have changed for good, for ``fingerprint``: a situation that comes back after a battle
    that gave experience, an item used or gained, a new species owned or a Safari Ball thrown is not the same one.
    Left out: flags (the Strength flag is set and cleared at every boulder), vars, money, HP and PP (a Pokémon
    loses HP to every fight of a real loop). "" on a lag frame."""
    parts = [t for t in sorted(facts.progress) if t.startswith(("exp:", "bag:"))]
    if parts:
        parts.append(f"own:{facts.snapshot.dex_owned}")
    safari = facts.data.get("safari")
    if safari is not None:
        parts.append(f"safari:{safari['balls']},{safari['steps']}")
    return ";".join(parts)


# --------------------------------------------------------------------------------------
# The manual-play panel
# --------------------------------------------------------------------------------------

PANEL_WIDTH = 44  # characters that fit in tools/play.py's side panel; longer lines are clipped there


def _wrap(text: str) -> list[str]:
    return textwrap.wrap(text, PANEL_WIDTH, subsequent_indent="   ", break_long_words=True) or [""]


def play_panel(bridge) -> list[str]:
    """Lines for ``tools/play.py --facts harness.gen3.facts:play_panel``. Read-only.

    The facts block exactly as the model reads it (under a ``---`` heading, blue in the panel),
    then the mode reader's own words (mode, detail, idle, what it waits for, printing, lag, whether
    a re-read is advised), the text map of the screen (``tilemap.render_compact``: the same tiles
    as the model's ``tile_grid`` text, narrower), the on-screen text under its own help switch,
    the fingerprint (shown with spaces after the bars so it wraps; the real string has none) and
    the milestones true
    right now. Lines are wrapped to the panel's width. The window shows about 27 lines under its
    own six, so in the overworld the map pushes the fingerprint and milestones off the bottom (F12
    dumps every line)."""
    try:
        profile = profile_for(bridge)
    except Exception as error:  # a different ROM: say so instead of raising
        return _wrap(f"not a supported ROM: {error}")
    facts = read_facts(bridge, profile)
    m = facts.mode_state
    now = current_milestones(facts.snapshot, profile)  # even on a lag frame: this is for a human
    lines = ["--- facts (what the model reads) ---"]
    for line in facts.text.splitlines():
        lines += _wrap(line)
    lines += [f"{m.mode} / {m.detail}  retry={int(facts.retry_advised)}",
              f"idle={int(m.idle)} wait={m.waiting_for} print={int(m.text_printing)} lag={int(bool(m.debug.get('lag')))}",
              "--- map (tile_grid switch; compact) ---"]
    tilemap = read_tilemap(bridge, profile, m)
    for line in (render_compact(tilemap) if tilemap is not None else ["(no map on screen)"]):
        lines += [line] if len(line) <= PANEL_WIDTH else _wrap(line)   # keep the grid's spacing
    lines += ["--- dialog text (own switch) ---"]
    for line in (facts.dialog_text.splitlines() if facts.dialog_text is not None else ["(none)"]):
        lines += _wrap(line) if line.strip() else [""]
    lines += _wrap("fp: " + fingerprint(facts, bridge.frame).replace("|", "| "))
    lines += _wrap("milestones: " + (", ".join(x for x in MILESTONES if x in now) or "none"))
    return lines
