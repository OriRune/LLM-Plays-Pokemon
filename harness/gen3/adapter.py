"""The Gen 3 adapter: ``Gen3Adapter(bridge)`` implements ``harness.core.interfaces.Adapter``.

It is handed a bridge (it never builds one), picks the ROM profile from the bridge's ROM
identity (``UnsupportedRomError`` for anything else) and joins the readers, the press
executor (``actions.py``) and the milestone latch.

Time only moves in ``act``, ``start``, ``observe`` (a frame or two, only when the facts
advise a re-read) and ``fingerprint`` (same). Everything else only reads.

State that must survive a checkpoint, saved beside the emulator state as
``<path>.adapter.json``: the milestone latch (at start and reached, in order) and whether
the emulator sits exactly where the last settle ended, and the battle watch (``battles``, below).
With these restored, a run that loads a checkpoint behaves exactly as one that never stopped.

When to ask for a reflection. ``ActResult.reflect`` is set when a battle ended in the act and
something in it is worth thinking back over: a trainer, a loss, a Pokémon that fainted, a
change in the team, or an opposing species not fought before in this trial (``battles.py``,
which gives the reasons). A plain wild battle asks for nothing. The ``BattleWatch`` follows the
same settled readings as the exploration memory; its state (species fought, the battle going
on, a reason not yet taken) is saved in the sidecar as ``battles``. A checkpoint load takes the
saved battle and adds the saved species to the live ones, as the exploration memory does;
``resume`` with ``keep_memory`` false starts with no species fought; ``start`` clears it all.

Exploration memory (``explore.py``). Every settled reading of the game (the facts after
each press, each auto-advance press, and at ``observe`` and ``fingerprint``) is handed to
the trial's ``Explorer`` (with ``read_people``: who is on screen and whom a script is running
for, for the memory of people met) and turned into novelty tokens; ``observe`` returns the memory of
the current map as ``explored_text`` (None in a battle) and every novelty token met since the
previous ``observe`` as ``novelty`` (None in a battle: the tokens wait for the first observation
after it); ``untried_text`` (None in a battle) names what the memory
holds as not tried yet in the current place (``Explorer.untried_text``). The memory is cleared by ``start``. It is memory of what
the model has seen, like its notes, so a checkpoint load does not take it back: the memory
saved beside the checkpoint is added to the live one (a union, which is the live one in a
running trial, and the saved one in a fresh adapter). Only where the player was is
forgotten, so the jump is not taken for an exit. Nothing here steps the emulator, and a
replay, which makes the same calls, rebuilds the same memory.

Each ``act`` advances the memory's act clock (``Explorer.begin_act``), which counts the passes
through each exit for the explored text and the way-back note (WP7.12). When the last
conversation that ended in the act showed the same text as at least ``SAME_TEXT_TIMES`` before it
with the same person or thing, a sentence saying so ("The item ball at (8,4) showed the same text
as the last 3 times.") is added to ``ActResult.blocked_note``, which the core shows under the same
switches as the other notes on the map (``action_feedback`` and ``tile_grid``). So is the sign
sentence of WP7.21 (``Explorer.same_sign_note``: "The sign at (4,7) showed the same text as the last
2 times you read it ("RED's house").") for the last sign reading that ended in the act.

``act`` also takes ``WalkTo`` items (the ``pathfinder`` switch; the core passes them only when
it is on): the executor finds the way over the whole current map and walks it press by press
under the same stop events (``actions.py``, "Walking"; ``pathfind.py``), and ``GoTo`` items
(same switch): a walk toward a place the exploration memory names, through the exits it has
recorded (``places.py``; ``actions.py``, "Going to a place"). The memory records with each exit
used the map it led to, so old sidecars, which hold only the name, still load.
With ``walk_around`` (a ``WalkAround``, passed only when that switch is on) a blocked leading run of
direction presses may be walked around (``actions.py``, "Walking around").
WP7.33. ``act(..., explore=True)`` (the ``explore_action`` switch; the core passes True on a turn it offers
the action, False on others) lets an ``Explore`` item walk to the exploration target (``actions.py``,
"Exploring"): the executor asks ``_explore_target``, which gives the target of the last ``observe`` while
the player stands where that observation was read and was free, else ``Explorer.target`` from where the
player stands now (``count=False``: asking does not change what the memory holds of its targets).

The same two texts with what the planner knows of the current map (WP7.9; ``explore.py``, "Ways
from here": no way found, long ways, how a door is entered) are built at every ``observe`` with
``WayReader`` and kept in ``last_reach_texts``; when ``Observation`` has the fields
``explored_reach_text`` and ``untried_reach_text`` they go there too, for the core to show in place
of the plain ones under the ``pathfinder`` switch. That costs about 0.3 to 0.7 ms when the player
has not moved, 1 to 5 ms after a move, and 10 to 27 ms on the first reading of a map.

WP7.13. ``map_text`` is the text map of the screen alone; ``map_memory_text`` (kept in
``last_map_memory_text``, and in ``Observation.map_memory_text`` when the dataclass has it) is the
same map with what the exploration memory knows (``Explorer.map_notes``: where doors lead and how
often they were used, signs' texts, what people said). ``target_text`` (``last_target``, and
``Observation.target_text`` when it exists) is the exploration target's line (``Explorer.target``).
``place_of(text)`` says which place a goal's coordinates point at, and ``label_now(label)`` turns a
location label written before WP7.13 ("Player's House") into today's ("your house").

WP7.15. The exploration memory also keeps the visits to each place and the last map changes
(``explore.py``, "Visits"). ``act`` gives ``Explorer.visit_note`` for an act that changed the map
(kept in ``last_visit_note``; in ``ActResult.visit_note`` when the dataclass has it, and in the act's
details as ``visit_note``), and ``observe`` gives the route line (``last_route_text``;
``Observation.route_text`` when it exists; None in a battle). When the departure note names the door
the WP7.12 repeat count of the same act is about ("You have gone through the door between ..."),
``ActResult.visit_note_replaces`` holds that sentence of ``blocked_note``: the departure note is
preferred, since it also says what came of the visit behind that door, and the core leaves the
sentence out when it shows the visit note. ``blocked_note`` itself is unchanged.

WP7.19. Each reading also hands the exploration memory the story (flags set, story vars, milestones:
``_story``); a change clears the stops it remembers (``explore.py``, "Stops that hold"). Since WP7.49 it
is ``evidence.stop_story``, which leaves out the quest log's bookkeeping: the progress tokens' flag count
went up and down at every door (``FLAG_SYS_QL_DEPARTED``), so a stop never outlived a trip through one.

Three more methods beyond the ``Adapter`` protocol serve the watch window and read only:
``icon(key)`` (a party icon as a PNG, read from the ROM), ``team_now()`` and the ``team`` and
``opposing`` of each observation (see ``team.py``).

Two methods beyond the ``Adapter`` protocol, which the core uses when they are there:
``resume(path, keep_memory=...)`` loads a checkpoint as the start of a new trial (a run
resumed from a save: every milestone reached by then is latched as at the start, and the
exploration memory is the checkpoint's or empty), and ``save_info()`` says where the game
stands (location, place with its part, party, badges, money, milestones) for a save's listing,
reading RAM only.

WP5.9. Every ``act`` also looks for moments worth a checkpoint (``savepoints.py``: a map read for the
first time, a new part of a place, a battle with a boss trainer beginning, a badge, a key item, HM or TM,
a field move learned, a white-out) and keeps them for ``save_moments()``, which the loop asks at each turn
end with ``run.event_checkpoints`` on, together with whether the game then is a free start. The parts
stood in are saved in the sidecar as ``save_points``. Nothing here changes what the game or the model sees.

``on_text_box`` (an attribute, None by default) is a callback for someone watching: set it to a
callable taking one dict and the executor calls it for each text box as the game shows it, and
just before A or B advances a finished box (``actions.py``, "Text boxes as they go by"). It never
changes what the game does; with None it costs nothing.

WP7.27. The event log (``events.py``): every settled reading is also handed to an ``EventLog``, which
keeps the moments the game's own state changed (a kind of item entering or leaving the bag, the
party, a badge, a battle lost or won against a trainer, a milestone, a scene that changed a story
flag or var) with the words the game showed around them. ``observe`` gives its last events as
``events_text`` (also in battle; None before the first event), kept in ``last_events_text``. Saved
in the sidecar as ``events``; a checkpoint load adds the saved events to the live ones, as the
exploration memory does, and ``resume`` with ``keep_memory`` false starts with none.
WP7.30: ``observe`` also gives ``asked_text``, the newest thing the game asked or told the player to
do that still stands (``EventLog.asked_text``), from the same log and sidecar.

WP7.29. ``Gen3Adapter(bridge, menu_choice=True)`` (the ``menu_choice`` switch, given by the core the
way ``map_style`` is) changes what the model is shown of a menu: while a menu the executor can choose
from is on screen (``mode.read_mode(..., menu=True)`` gives its ``Menu``), ``Observation.dialog_text``
is ``mode.choice_text`` of it: the question, the entries one per line with what each shows, and how
to pick one, with no cursor and no grid. Everything else (the facts, the fingerprint, the feedback, the
exploration memory) reads the game as before. ``act`` runs ``Choose`` items whatever the flag says:
the core passes them only when the switch is on (``actions.py``, "Choosing from a menu").

WP8.18. ``observe`` gives ``story_mark`` (``evidence.story_mark``: a digest of the story flags, the
milestones reached and the key items, which walking, wild battles, money and experience do not change),
and ``goal_evidence(text, about, turns_ago)`` gives the goal ladder its evidence from the event log and
the exploration memory (``evidence.py``). For "a place entered for the first time" the adapter keeps
the exploration memory's act clock at the first reading of each map (``_arrivals``), saved in the
sidecar as ``arrivals``; a map the memory held before that record (an older sidecar) counts as known
from the start.

WP2.18. A ``StatusClock`` (``conditions.py``) sees the party of every settled reading on the event log's act
clock and keeps, per party member (personality and OT id), the act its status condition was first seen in;
``observe`` gives the facts block with that age after each condition (``facts.facts_text``:
``paralysis (since 312 turns ago)``, or ``since at least ...`` when the start was not seen). Saved in the
sidecar as ``status_ages``; a checkpoint load takes the saved entries, and an older sidecar loads with
none (the conditions then shown get an unknown start). ``resume`` with ``keep_memory`` false starts with
none, as the event log's clock starts again.

``operator_command(text)`` runs one testing command typed by the operator (give an item, set a
flag, heal the party; ``cheats.py``). It writes RAM between frames and never steps the emulator.

WP8.33. A ``Learned`` ledger (``learned.py``) sees every settled reading (battles begin and end there) and
each act's text boxes and item counts (how each move fared against each foe, what each item did), and keeps
from the event log where items were got and the badges and milestones with their place.
``game_knowledge(words, tokens)`` gives the section "What you have learned in this game" from it and the
exploration memory, ranked by the battle going on, the place, and the words of the goals the core passes
(the core shows it under the ``game_knowledge`` switch and logs it always). Saved in the sidecar as
``learned``; a checkpoint load merges the saved ledger into the live one, and ``resume`` with
``keep_memory`` false starts with none. Reads memory only; no frame passes.

WP7.40. In the new-game intro no map is loaded yet (``mode.before_world``; the facts carry
``data["intro"]``, their location is ``facts.INTRO_LOCATION`` and no milestone is true). Its readings go
to no memory: nothing is explored, nobody met, no event logged, no novelty counted (``novelty`` is None,
as in a battle), and ``explored_text``, ``untried_text`` and the target are None. The memories start with
the first reading in the bedroom. A ``TypeName`` (the ``naming`` switch) is run by the executor
(``actions.py``, "Typing a name") on any naming screen, the intro's and a nickname's alike.

WP8.36, looking around. ``inspect_cards()`` gives the info cards a person may open while watching
(``cards.py``: the party in full, the bag with descriptions, the trainer, the place); it builds them on a
throwaway copy of the adapter's own attributes, so even a cache filled while reading stays out of the
trial. ``snapshot()`` keeps the emulator's state (``Bridge.state_bytes``) and the adapter's attributes as
they are, and swaps a deep copy in (sharing only the bridge, the profile, the icon cache and the loop's
text-box callback): the presses of a look-around run through the normal ``act`` on that copy.
``restore(snapshot)`` loads the state, swaps the untouched originals back, and checks the RAM (EWRAM and
IWRAM), the video memory (palette, VRAM, OAM), the picture and a digest of the adapter's memories (the
sidecar's fields) against the values taken at the snapshot, loading once more if one differs. A load
leaves a few audio bookkeeping bytes of the state different from a run that never loaded (see AGENTS.md),
so the state bytes themselves are not compared.

WP8.45. A ``BattleRecord`` (``battlerecord.py``) sees every settled reading's facts data and each act's text boxes
and keeps the wild battles fought (where, the foe, how each ended, the ball a catch was made with) and the last
catch. ``battle_record(words)`` gives, while the last ``observe`` was in a wild battle and the goal texts the core
passes (pinned goals, goals, side goals) hold one about catching (``battlerecord.catch_goal``: a light reading of
the model's own words, "catch", "capture", "new pokemon", a ball to throw), the tally of the last wild battles
fought while catching and the last catch, and the facts block of that ``observe`` with them right after the
opponent and active lines; the core shows that block in place of ``facts_text`` under the ``battle_record`` switch
and logs the lines always. Nothing in trainer battles, outside battle or without a catch goal. Saved in the sidecar
as ``battle_record``; a checkpoint load adds the saved battles, ``resume`` with ``keep_memory`` false starts with
none. Reads memory only; no frame passes.

WP8.53 to WP8.55 (each logged by the core whatever its switch says). ``catch_facts(words, turn)`` gives, in a
wild battle under a catch goal at its first prompt and at the action menu, the party's size, where the game
said the last catch went, the foe's species against the party and the catches seen, and a species a goal
names (``catchfacts.py``; ``facts_text`` / ``facts_text_record``: the facts with the lines, without and with the
battle record's). ``menu_picks()`` gives the move-list picks of the last act and ``menu_now()`` the move decision
of the last ``observe`` (``menupicks.py``), for the core's ``said_pressed``. A ``RemedyRecord``
(``remedies.py``) sees each act's readings, presses and boxes and keeps the healing the player saw work and the
attempts that did nothing; ``remedy_record(words, turn)`` gives its line at a heal decision. Saved in the sidecar
as ``remedies``; a checkpoint load merges, ``resume`` with ``keep_memory`` false starts with none. The battle
record's ages now count the core's turns (``battle_record(words, turn)``). Read memory only; no frame passes.

WP8.46. ``goal_tie(goal_text, about)`` gives one line tying a goal to something the player can reach
(``goal_tie.py``): a place the memory holds and the exits by ways used, a person, sign, door or item ball at a
coordinate the goal names and the planner's steps to it, the nearest tall grass for a catch goal once a seen text
tied wild Pokémon to grass, the nearest Pokémon Center the player has been in for a healing goal. Only while the
last ``observe`` found the player free in the field; the core asks it for the first goal and shows it under the
``goal_tie`` switch. Nothing new is saved: it reads the exploration memory and the clue watch's texts.

WP8.39. A ``ClueWatch`` (``clue_watch.py``) keeps every text the player saw outside battle, with place,
act and who showed it (``seen_texts``), and gives ``ActResult.clue_trigger`` for an act whose text says
something blocks the way (a tree checked, a scripted stop, a blocking thing named by the blocked note, a
sentence such as "the road's closed"); the core finds the earlier texts sharing a rare word in capitals with
it (``harness.core.clues``). Saved in the sidecar as ``clues``; a checkpoint load merges, ``resume`` with
``keep_memory`` false starts with none.

WP8.60. A ``ProgressRecord`` (``progress.py``) sees every settled reading and every boulder push as it happens
(``Executor.on_push``) and keeps the ground the player opened by pushing a boulder onto a floor switch, the pushes that
did it and how it was closed again; ``progress_record()`` gives its two texts for the last ``observe``. Saved in the
sidecar as ``progress``; a checkpoint load merges, ``resume`` with ``keep_memory`` false starts with none. The act's
pushes, openings and losses are in ``act_details`` as ``progress``.

WP7.90. An ``ObstacleRecord`` (``obstacles.py``) keeps the obstacles the player tried again and again: a walk_to or
go_to that found no way (from the act's walks) and a step that started a message by itself after which the game put the
player back (the exploration memory's stop at the reading, completed at the first free reading after it), each try
stamped with the story, the boulders' tiles, the collision of the map, the party's moves and the key items.
``obstacle_record()`` gives its text for the last ``observe``. Saved in the sidecar as ``obstacles``; a checkpoint load
replaces it, ``resume`` with ``keep_memory`` false starts with none. The act's tries are in ``act_details`` as
``obstacles``.
"""
from __future__ import annotations

import copy
import dataclasses
import hashlib
import json
import re
import struct
from pathlib import Path
from typing import Any, Sequence

from harness.core.interfaces import ActResult, Action, Button, Hud, Observation, Scenario, TeamMember, WalkAround
from harness.core.interfaces import Moment
from harness.gen3.party import STATE_OK
from harness.gen3.actions import Executor, Settle, box_text, frame_fingerprint, strength_usable, surf_usable
from harness.gen3.battlerecord import BattleRecord, with_lines
from harness.gen3.catchfacts import lines as _catch_lines        # WP8.53
from harness.gen3.menupicks import menu_now as _menu_now, picks as _menu_picks   # WP8.54
from harness.gen3.remedies import RemedyRecord                    # WP8.55
from harness.gen3.battles import BattleWatch
from harness.gen3.cards import build_cards
from harness.gen3.cheats import Cheats
from harness.gen3.clue_watch import ClueWatch, party_names
from harness.gen3.conditions import StatusClock
from harness.gen3.events import BADGES, EventLog, read_story_bytes
from harness.gen3.recap import recap_points as _recap_points
from harness.gen3.claims import claim_evidence as _claim_evidence
from harness.gen3.claimtest import offer as _claim_test_offer
from harness.gen3.claimtest import step as _claim_test_step
from harness.gen3.evidence import goal_evidence, stop_story, story_mark
from harness.gen3.explore import (SAME_TEXT_TIMES, Explorer, Target, WayReader, map_size, novelty_tokens, read_people,
                                  read_sign)
from harness.gen3.facts import BADGE_NAMES, STRENGTH_OFF_WORDS, Facts, facts_text, place_label, read_facts
from harness.gen3.goal_menu import goal_candidates, is_small_room
from harness.gen3.goal_tie import tie as _goal_tie
from harness.gen3.ground import closed_places_words, read_ground
from harness.gen3.lefthere import read_left                      # WP7.79
from harness.gen3.mode import choice_text, is_demonstration
from harness.gen3.parts import PartsBook
from harness.gen3.icons import IconCache
from harness.gen3.learned import DEFAULT_TOKENS as KNOWLEDGE_TOKENS, Learned, reading_from_data
from harness.gen3.milestones import MilestoneTracker, is_trial_only
from harness.gen3.owned import owned_species
from harness.gen3.places import PlaceGuide
from harness.gen3.profiles import profile_for
from harness.gen3.progress import ProgressRecord                  # WP8.60
from harness.gen3.obstacles import KEY_POCKETS, ObstacleRecord, ground_bits, stamp_from_parts   # WP7.90
from harness.gen3.reader import Reader
from harness.gen3.savepoints import MAX_KEPT as MAX_SAVE_MOMENTS, SavePoints, is_free as _free_start
from harness.gen3.savepoints import BATTLE_TYPE_TRAINER, BOSS_CLASSES, party_wiped, whited_out_text
from harness.gen3.trainers import TRAINER_CLASS, TRAINER_SIZE, TRAINERS_COUNT, trainer_name
from harness.gen3.scenarios import scenario_table
from harness.gen3.stopwatch import (StopReader, Values as StopValues, coord_events_at, header_of, scene_speaker,
                                    stop_speaker)
from harness.gen3.team import TeamTracker, hud_of
from harness.gen3.tilemap import STYLES as MAP_STYLES, TileMap, coord_row, flash_level, read_tilemap, render
from harness.gen3.tilemap import BOULDER_WORD, switch_facts_line, switch_pressed
from harness.gen3.transcript import BattleTranscript, MoveTable, legal_moves  # WP8.52
from harness.gen3.moverecord import MoveRecord, learning_box  # WP7.91

SIDECAR_SUFFIX = ".adapter.json"
SB1_TRAINER_REMATCHES = 0x063A  # SaveBlock1.trainerRematches (include/global.h), u8 per local id
MAX_REMATCH_ENTRIES = 100       # MAX_REMATCH_ENTRIES (include/constants/global.h)
SIDECAR_VERSION = 1

INSPECT_CHECKS = (
    # (check name, ((address, size), ...)): the GBA memory map's regions, as the bridge maps them
    ("ram", ((0x02000000, 0x40000), (0x03000000, 0x8000))),                       # EWRAM, IWRAM
    ("video", ((0x05000000, 0x400), (0x06000000, 0x18000), (0x07000000, 0x400))),  # palette RAM, VRAM, OAM
)
"""What ``restore`` compares after a look-around besides the picture and the adapter's memories (WP8.36)."""
INSPECT_TRIES = 2
"""Loads ``restore`` makes before it says the game could not be put back."""


@dataclasses.dataclass
class InspectSnapshot:
    """What ``Gen3Adapter.snapshot`` keeps (WP8.36): the emulator state, the adapter's own attributes as they
    were (never touched while the look-around runs on a copy), and the digests ``restore`` checks against."""

    state: bytes
    saved: dict[str, Any]
    digests: dict[str, str]

DIALOG_OPENED = "a dialog opened"
"""The executor's words for a field text box that came up (``actions.py``); after a conversation with a
person the memory has a name for, the adapter adds who it was with (``_talk_feedback``, WP7.44)."""

PROMPT_TEXT = """\
Buttons in this game:
- A: talk to the person you face, check the thing in front of you, choose the highlighted menu entry, and show the next text.
- B: cancel, go back or close a menu. It also shows the next text.
- UP, DOWN, LEFT, RIGHT: walk one tile per press in that direction. In a menu they move the cursor.
- START: open the menu.
- SELECT: rarely needed.
People often say what to do next, give or sell things, or stand in the way until something is done. Talking to someone you have not talked to yet is rarely wasted."""


_DIRECTION = {Button.UP: "up", Button.DOWN: "down", Button.LEFT: "left", Button.RIGHT: "right"}
_OBSERVATION_FIELDS = {f.name for f in dataclasses.fields(Observation)}
_REACH_FIELDS = {"explored_reach_text", "untried_reach_text"} <= _OBSERVATION_FIELDS
"""Whether ``Observation`` has the fields for the texts with the planner's marks (WP7.9)."""
_MAP_MEMORY_FIELD = "map_memory_text" in _OBSERVATION_FIELDS
_TARGET_FIELD = "target_text" in _OBSERVATION_FIELDS
"""Whether ``Observation`` has the fields for the text map with the memory's labels and for the
exploration target (WP7.13)."""
_ROUTE_FIELD = "route_text" in _OBSERVATION_FIELDS
_VISIT_FIELDS = {"visit_note", "visit_note_replaces"} <= {f.name for f in dataclasses.fields(ActResult)}
_MOMENT_FIELD = "moment" in {f.name for f in dataclasses.fields(ActResult)}
_MOMENTS_FIELD = "moments" in {f.name for f in dataclasses.fields(ActResult)}
"""Whether ``ActResult`` has the moments by kind (``[character] monologue``, Dec 15, 2026)."""
_CLUE_FIELD = "clue_trigger" in {f.name for f in dataclasses.fields(ActResult)}
"""Whether ``ActResult`` has the blocker for the core's clue matcher (WP8.39)."""

# The moments an act can end on (``ActResult.moment``, WP8.22): read only under the core's ``character`` switch.
MOMENT_TALK = "a conversation just ended"
MOMENT_BATTLE_TURN = "a battle turn just played out"
MOMENT_BATTLE_END = "a battle just ended"

BATTLE_TURN_COUNTER = 0x13
"""``gBattleResults.battleTurnCounter`` (u8; ``struct BattleResults``, include/battle.h): set to 0 when a battle
starts and raised by one at the end of every turn that does not end the battle (battle_main.c)."""
"""Whether ``Observation`` has the route line and ``ActResult`` the visit note (WP7.15)."""
_EVENTS_FIELD = "events_text" in _OBSERVATION_FIELDS
"""Whether ``Observation`` has the event log's text (WP7.27)."""
_ASKED_FIELD = "asked_text" in _OBSERVATION_FIELDS
"""Whether ``Observation`` has the line of what the game last asked (WP7.30)."""
_MARK_FIELD = "story_mark" in _OBSERVATION_FIELDS
"""Whether ``Observation`` has the story mark (WP8.18)."""
_FIELD_TEXT = frozenset({"dialog", "yes_no", "multichoice"})
_FREE = frozenset({"free", "walking"})
"""Mode details of the overworld where the player can walk: the only readings whose target line the
model is shown (WP7.24; turn 477 of the Nov 30 Qwen run showed it on the nurse's YES/NO)."""
def _story(facts: Facts, story_bytes: tuple[bytes, bytes], reached, profile) -> str | None:
    """The story as the exploration memory sees it (WP7.19, WP7.49: ``evidence.stop_story``): the flags set
    and the story vars less the quest log's bookkeeping, and the milestones reached (latched, ``reached``,
    with those that hold now: ``reached_viridian_city`` and ``left_house`` come and go with the map), which
    change when an item ball is taken, a trainer beaten or a scene played; None on a reading without
    progress (a lag frame). A change clears the memory's stops that nothing readable decides (WP7.54: the
    others go when their own flags and vars change, ``_stop_watch``)."""
    if not facts.progress:
        return None
    return stop_story(*story_bytes, set(reached) | set(facts.milestones_now), profile)


class _ReadingExecutor(Executor):
    """The press executor, handing every cleared reading (with the button pressed since the
    previous one) to ``listener``. Behaves exactly as ``Executor`` otherwise."""

    def __init__(self, bridge, profile, listener):
        super().__init__(bridge, profile)
        self._listener = listener
        self._button: Button | None = None
        self.part_of = None
        """Called with every facts read (after ``listener``): sets ``Facts.part`` (WP7.43)."""

    def press(self, button, log) -> None:
        self._button = button
        super().press(button, log)

    def facts(self):
        facts, cleared = super().facts()
        button, self._button = self._button, None
        if cleared:
            self._listener(facts, button)
        if self.part_of is not None:
            self.part_of(facts)
        return facts, cleared


#: Under the ``naming`` switch, the last line of the naming screen's text: the rules say it once at the top of
#: the prompt, and in the app's first real game Qwen3.6 35B pressed its way through 25 turns of letters beside
#: a keyboard that never mentioned it.
TYPE_NAME_LINE = 'To enter a whole name at once, send {"type": "NAME"}: it clears what is there, types it and confirms.'


class Gen3Adapter:
    """One adapter per trial. See the module docstring."""

    def __init__(self, bridge, map_style: str = "grid", menu_choice: bool = False,
                 choice_types: bool = True, states_dir: str = "", naming: bool = False):
        if map_style not in MAP_STYLES:
            raise ValueError(f"prompt.map_style: unknown map style {map_style!r}; this adapter knows {MAP_STYLES}")
        self.map_style = map_style
        self.states_dir = states_dir
        """Folder the scenarios' start states are taken from (``run.states_dir``), or "" for ``states/``."""
        self.choice_types = bool(choice_types)
        self.menu_choice = bool(menu_choice)
        """Show a menu as a list of entries to choose from (the ``menu_choice`` switch; WP7.29)."""
        self.bridge = bridge
        self.profile = profile_for(bridge)
        self.executor = _ReadingExecutor(bridge, self.profile, self._on_reading)
        self.tracker = MilestoneTracker()
        self.explorer = Explorer()
        self.explorer.parts = PartsBook.from_rom(bridge, self.profile)   # places of several parts (WP7.43)
        self.executor.ground.memory = self.explorer.parts.objects      # each map's blocks when last seen (WP7.65)
        self.executor.ground.book = self.explorer             # what leaving a map undid (WP7.77)
        self.executor.ground.label = self._map_label
        self.executor.places = PlaceGuide(self.explorer)   # go_to names places from this memory
        self.executor.part_of = self._set_part
        self.executor.explore_target = self._explore_target   # an explore walks to this memory's target (WP7.33)
        self.executor.claim_test_step = self._claim_test_step  # a claim's test walks over this memory's ways (WP8.43)
        self.executor.naming = bool(naming)                    # the type action exists (the ``naming`` switch)
        self.executor.person_names = self.explorer.names      # trainers by name in the notes on the map (WP7.44)
        self._flags = Reader(bridge, self.profile)
        self._ways = WayReader()
        self.last_reach_texts: tuple[str | None, str | None] = (None, None)
        """``explored_text`` and ``untried_text`` of the last ``observe`` with the planner's marks
        (see the module docstring), whether or not ``Observation`` carries them."""
        self.last_map_memory_text: str | None = None
        """The text map of the last ``observe`` with what the exploration memory knows (WP7.13),
        whether or not ``Observation`` carries it."""
        self.last_target: Target | None = None
        """The exploration target of the last ``observe`` (WP7.13); its ``text`` is ``target_text`` when
        ``target_shown``."""
        self.target_shown = False
        """The last ``observe`` found the player free to walk, so its target line is shown (WP7.24)."""
        self._target_at: tuple[str, int, int] | None = None
        """Where the player stood (map key, x, y) at the last ``observe`` whose target line was shown."""
        self.last_route_text: str | None = None
        """The route line of the last ``observe`` (WP7.15), whether or not ``Observation`` carries it."""
        self.last_visit_note: tuple[str | None, str | None] = (None, None)
        """The visit note of the last ``act`` and the blocked-note sentence it replaces (WP7.15),
        whether or not ``ActResult`` carries them."""
        self._novelty: set[str] = set()
        self._owned_before: int | None = None
        """The number of species owned at this adapter's first reading: not news by itself, or a game resumed from a
        save older than the ``owned:`` token (WP8.59) would count as having met something new."""
        self._reading: tuple[Facts, TileMap | None] | None = None
        self._team = TeamTracker()
        self._icons = IconCache(bridge, self.profile)
        self._battles = 0
        """Battles entered so far in this adapter's life; numbers the episode label."""
        self._in_battle = False
        self._battle_watch = BattleWatch()
        self.events = EventLog()
        """The event log (WP7.27; ``events.py``)."""
        self.last_events_text: str | None = None
        """The event log's text of the last ``observe``, whether or not ``Observation`` carries it."""
        self.status_clock = StatusClock()
        """How long each party member has had its status condition, on the event log's clock (WP2.18)."""
        self.learned = Learned.for_profile(self.profile)
        """What the player has learned in this game (WP8.33; ``learned.py``)."""
        self.clues = ClueWatch()
        """The texts seen and the clues at blockers (WP8.39; ``clue_watch.py``)."""
        self.wild_record = BattleRecord()
        """The wild battles fought and the last catch (WP8.45; ``battlerecord.py``)."""
        self.transcript = BattleTranscript()
        """Every box of every act a battle touched, and the uses derived from them (WP8.52; ``transcript.py``)."""
        self.move_ledger = MoveRecord()
        """The player's own record with each party member's moves (WP7.91; ``moverecord.py``)."""
        self._learning: tuple[str, str] | None = None
        """The last "<NICK> wants to learn the move X." box seen (WP7.91)."""
        self._move_turn: int | None = None
        """The core's turn of the last ``move_record`` call: the act that follows is that turn's (WP7.91)."""
        self._forget_member: str | None = None
        """The summary screen's Pokémon on the move to forget of the last ``observe`` (WP7.91)."""
        self._decision_data: dict[str, Any] | None = None
        """The facts data of the last ``observe`` (WP8.52: ``matchup_line`` reads it)."""
        self._observed: tuple[str, str] | None = None
        """The mode and the facts block of the last ``observe`` (for ``battle_record``)."""
        # --- WP8.53 to WP8.55 ---
        self._observe_data: dict[str, Any] | None = None
        """The facts data of the last ``observe`` (``catch_facts``, ``menu_now``, ``remedy_record``)."""
        self._catch_battle: Any = None
        """The battle record's open battle the last ``catch_facts`` was asked in (its first prompt)."""
        self.last_menu_picks: list[dict[str, Any]] = []
        """The move-list picks of the last ``act`` (``menupicks.picks``)."""
        self.remedies = RemedyRecord()
        """The healing the player saw work and the attempts that did nothing (``remedies.py``)."""
        # --- end WP8.53 to WP8.55 ---
        self.progress = ProgressRecord()
        """The ground the player opened with a boulder, and how it was lost (WP8.60; ``progress.py``)."""
        self.obstacles = ObstacleRecord()
        """The obstacles the player tried again and again, and what changed between the tries (WP7.90)."""
        self.executor.on_push = self._on_push
        self.executor.on_spoke = self._on_spoke
        self._arrivals: dict[str, int] = {}
        """By map key: the exploration memory's act clock at the first reading on that map (WP8.18); 0
        for the trial's first place and for maps known before the record began."""
        self.last_story_mark: str | None = None
        """The story mark of the last ``observe`` (WP8.18), whether or not ``Observation`` carries it."""
        self._cheats: Cheats | None = None
        self.last_details: dict[str, Any] = {}
        """Diagnostics of the last ``act`` (settle results, cap hits, policy rows), for the log."""
        self.save_points = SavePoints(BADGE_NAMES)
        """Moments worth a checkpoint (WP5.9; ``savepoints.py``), found in every act."""
        self._save_moments: list[Any] = []
        """The moments found since the core last asked (``save_moments``), at most ``MAX_SAVE_MOMENTS``."""

    @property
    def on_text_box(self):
        """The text box callback (see the module docstring); None when nobody watches."""
        return self.executor.on_text_box

    @on_text_box.setter
    def on_text_box(self, callback) -> None:
        self.executor.on_text_box = callback

    # --- exploration memory ---------------------------------------------------------

    def _stop_watch(self):
        """What decides each stop, for ``Explorer.update`` (WP7.54): (map key, tile) -> (the values of the
        flags and vars that decide a stop there, whether a coord event there fires now), or None when nothing
        readable decides it; and ``closed``, where a stop puts everybody back who steps onto it (WP7.83). The save
        block's flags and vars are read once, at the first stop asked about. Not on a lag frame (the save block may
        be half-moved): the caller passes None then."""
        return StopReader(self.bridge, self.profile, self._flags)

    def _stop_speaker(self, key: str):
        """Who a stop's scene on map ``key`` turns to before its message, for ``Explorer.update`` (WP7.57):
        tile -> ``stopwatch.StopSpeaker`` or None, from the coord events at the tile that fire now. Not on a lag
        frame (the caller passes None then)."""
        values = StopValues(self._flags)
        return lambda tile: stop_speaker(self.bridge, self.profile, key, tile, values.get)

    def _on_reading(self, facts: Facts, button: Button | None) -> None:
        if facts.data.get("intro"):
            # The new-game intro (WP7.40): no map is loaded, so there is nothing to explore, nobody to
            # meet and no story yet; the memories start with the first reading in the game world.
            self._reading = (facts, None)
            return
        if self.explorer.parts is not None and facts.party:
            self.explorer.parts.surf = surf_usable(facts)     # water joins ground in the parts (WP7.64)
        tm = read_tilemap(self.bridge, self.profile, facts.mode_state)
        size = map_size(self.bridge, self.profile) if tm is not None else None
        s = facts.snapshot
        key = f"{s.map_group}.{s.map_num}"
        if key not in self._arrivals:
            self._arrivals[key] = self.explorer.acts
        battle = facts.battle if facts.mode == "battle" else None
        people = read_people(self.bridge, self.profile, self._flags, key,
                             trainer_battle=battle is not None and bool(battle.is_trainer))
        field_text = facts.mode_state.detail in _FIELD_TEXT
        story_bytes = read_story_bytes(self.bridge, self._flags)
        stop_before = self._stop_here(key, s.x, s.y)                      # WP7.90
        came = self._reading[0].snapshot if self._reading is not None else None
        self._novelty |= self.explorer.update(key, facts.location, s.x, s.y, tm, size,
                                              _DIRECTION.get(button) if button is not None else None, people,
                                              read_sign(self.bridge, self.profile, facts), s.facing,
                                              field_text, facts.dialog_text if field_text else None,
                                              _story(facts, story_bytes, self.tracker.all_true(), self.profile),
                                              lambda t: coord_row(self.bridge, self.profile, t),
                                              self._stop_watch() if facts.progress else None,
                                              self._stop_speaker(key) if facts.progress else None,
                                              free=facts.mode == "overworld" and facts.mode_state.detail in _FREE,
                                              scene=(lambda: scene_speaker(self.bridge, self.profile))
                                              if facts.progress else None)
        new = novelty_tokens(facts, tm, size)
        if facts.progress:
            if self._owned_before is None:
                self._owned_before = s.dex_owned
            if s.dex_owned == self._owned_before:
                new.discard(f"owned:{s.dex_owned}")
        self._novelty |= new
        self._mark_rematches(key)                       # WP7.74
        self._note_switches(facts, tm)                  # WP7.79
        self._note_ground(facts, key)                   # WP7.81
        self._reading = (facts, tm)
        self._battle_watch.see(facts)
        self.events.see(facts, *story_bytes, profile=self.profile, trainer=self.executor._trainer_now)
        self.status_clock.see(facts.party, self.events.acts)
        self.learned.see(self._learned_reading(facts), self.events.acts)
        self.wild_record.see(facts.data, self.events.acts)
        self.transcript.see(facts.data, self.events.acts)      # WP8.52: battles open and close on readings
        self._progress_reading(facts, key)                     # WP8.60
        self._obstacle_reading(facts, key, stop_before, came)  # WP7.90

    # --- WP7.90 ---

    def _stop_here(self, key: str, x: int, y: int) -> tuple[int, int] | None:
        """The exploration memory's stop on (x, y) of map ``key`` as (identity, times), to see whether a reading met it."""
        m = self.explorer.maps.get(key)
        info = m.stop_info.get((x, y)) if m is not None else None
        return (id(info), info.times) if info is not None else None

    def _obstacle_reading(self, facts: Facts, key: str, stop_before, came) -> None:
        """One settled reading for the obstacle record (WP7.90): a stop met here (the exploration memory counted a step
        onto this tile that started a message by itself), and the completion of the stop met before. Never fails the act."""
        if facts.mode_state.detail == "quest_log":
            return
        s = facts.snapshot
        try:
            m = self.explorer.maps.get(key)
            info = m.stop_info.get((s.x, s.y)) if m is not None else None
            if info is not None and m.stops.get((s.x, s.y)) == self.explorer.acts \
                    and (id(info), info.times) != stop_before:
                back = (came.x, came.y) if came is not None and (came.map_group, came.map_num) == (s.map_group, s.map_num) \
                    else None
                self.obstacles.stop_met(key, facts.location, (s.x, s.y), back, info.text, self.events.acts)
            free = facts.mode == "overworld" and facts.mode_state.detail == "free"
            self.obstacles.reading(key, (s.x, s.y), free, self.events.acts, lambda: self._obstacle_stamp(facts, key))
        except Exception:  # noqa: BLE001 - a record is help, never a reason to lose the act
            pass

    def _obstacle_stamp(self, facts: Facts, key: str) -> dict[str, Any]:
        """What the game keeps that could change an obstacle's answer, read now (``obstacles`` module docstring): the
        story (``evidence.stop_story``), the tiles of the map's Strength boulders, the collision of its blocks, the
        party's moves and the key items and TMs held."""
        from harness.gen3.ground import _blocked
        story = _story(facts, read_story_bytes(self.bridge, self._flags), self.tracker.all_true(), self.profile)
        objects = getattr(self.explorer.parts, "objects", None)
        boulders = [now for now, _ in objects.boulders(key).values()] if objects is not None else []
        rows = self.executor.ground.last(key)
        moves = [mv.name for p in facts.party for mv in (p.moves or ()) if mv.name]
        bag = facts.snapshot.bag or {}
        keys = [i.name for pocket in KEY_POCKETS for i in bag.get(pocket, ())]
        return stamp_from_parts(story, boulders, ground_bits(rows, _blocked), moves, keys)

    def _obstacle_walks(self, details: dict[str, Any], stamp: dict[str, Any] | None) -> None:
        """The act's walks for the obstacle record (WP7.90): a walk_to or go_to that found no way and pressed nothing is
        a try (stamped as the act began: nothing it did came before it); one that pressed something ends the record of
        its target."""
        reading = self._reading
        if reading is None or reading[0].data.get("intro"):
            return
        facts = reading[0]
        s = facts.snapshot
        key = f"{s.map_group}.{s.map_num}"
        try:
            for w in details.get("walks") or ():
                target = w.get("target")
                what = str(w["go_to"]) if w.get("go_to") else (f"({target[0]},{target[1]})" if target else "")
                if not what:
                    continue
                if w.get("ended") == "no_way" and not w.get("presses"):
                    start = w.get("start") or (s.x, s.y)
                    self.obstacles.walk_failed(key, facts.location, what, facts.part, (int(start[0]), int(start[1])),
                                               w.get("why"), self.events.acts, stamp)
                elif w.get("presses"):
                    self.obstacles.walk_went(key, what)
        except Exception:  # noqa: BLE001
            pass

    def _obstacle_begin(self) -> dict[str, Any] | None:
        """The start of an act for the obstacle record: where the player stands, and the stamp as the act begins."""
        reading = self._reading
        if reading is None or reading[0].data.get("intro"):
            self.obstacles.begin_act(None, None)
            return None
        s = reading[0].snapshot
        key = f"{s.map_group}.{s.map_num}"
        self.obstacles.begin_act(key, (s.x, s.y))
        try:
            return self._obstacle_stamp(reading[0], key)
        except Exception:  # noqa: BLE001
            return None

    def _obstacle_end(self, details: dict[str, Any], stamp: dict[str, Any] | None) -> dict[str, list] | None:
        """The end of an act for the obstacle record: its walks, where the act left the player, and what was recorded."""
        self._obstacle_walks(details, stamp)
        reading = self._reading
        if reading is not None and not reading[0].data.get("intro"):
            s = reading[0].snapshot
            self.obstacles.end_act(f"{s.map_group}.{s.map_num}", (s.x, s.y), self.events.acts)
        return self.obstacles.take_log()

    def obstacle_record(self) -> dict[str, Any] | None:
        """The obstacle record's text for the last ``observe`` (WP7.90; ``ObstacleRecord.view``): ``{"text",
        "contrast", "why", "obstacles", "tries", "dead"}`` while the player is free to walk on the map of an obstacle
        tried at least three times and the last act made a try of it, arrived on its map or came onto a tile it was
        tried from, or, not free, when the last act made a try of a stop and ended in the scene the same step started
        again; else None. Reads RAM (the story, the boulders, the blocks) and memory only; no frame passes."""
        reading = self._reading
        if reading is None or reading[0].data.get("intro"):
            return None
        facts = reading[0]
        s = facts.snapshot
        key = f"{s.map_group}.{s.map_num}"
        free = facts.mode == "overworld" and facts.mode_state.detail == "free"
        if not self.obstacles.any_shown(key):
            return None
        openings = [o.to_json() for o in self.progress.openings.values()]
        return self.obstacles.view(key, (s.x, s.y), facts.part, free, self.events.acts,
                                   self._obstacle_stamp(facts, key), openings)

    # --- end WP7.90 ---

    def _progress_reading(self, facts: Facts, key: str) -> None:
        """One settled reading for the progress record (WP8.60). Never fails the act."""
        if facts.mode_state.detail == "quest_log":
            return
        s = facts.snapshot
        ground = self.executor.ground.last(key) if facts.mode != "battle" else None
        try:
            self.progress.see(key, facts.location, (s.x, s.y), ground, self.events.acts, self._flags.var,
                              party_wiped(facts.data))
        except Exception as e:  # noqa: BLE001 - a record is help, never a reason to lose the act
            self.progress.failed(e)

    def _on_spoke(self, lid: int, tile: tuple[int, int], text: str) -> str | None:
        """An object's message came and closed by itself during one press (``Executor.on_spoke``, item 123)."""
        if self._reading is None:
            return None
        s = self._reading[0].snapshot
        key = f"{s.map_group}.{s.map_num}"
        self._novelty |= self.explorer.spoke(key, lid, text)
        m = self.explorer.maps.get(key)
        p = m.people.get(lid) if m is not None else None
        if p is None:
            return None
        return f"{self.explorer.speaker_of(key, lid) or f'the {p.word}'} at ({tile[0]},{tile[1]})"

    def _on_push(self, push, boulder: int) -> None:
        """A boulder the last press pushed (``Executor.on_push``), for the progress record (WP8.60)."""
        if self._reading is None:
            return
        s = self._reading[0].snapshot
        key = f"{s.map_group}.{s.map_num}"
        try:
            objects = getattr(self.explorer.parts, "objects", None)
            home = objects.home_of(key, boulder) if objects is not None else None

            def switch_var(tile):
                events = coord_events_at(self.bridge, header_of(self.bridge, self.profile, key), tile)
                return events[0][0] if events else None
            self.progress.pushed(boulder, push.start, push.to, home, self.events.acts, switch_var, push.fell)
        except Exception as e:  # noqa: BLE001
            self.progress.failed(e)

    @staticmethod
    def _learned_reading(facts: Facts):
        """The ledger's view of one reading (``learned.reading_from_data``), with the message box as the
        event log takes it and whether the battle is one the game plays by itself."""
        reading = reading_from_data(facts.data)
        if reading is not None:
            ms = facts.mode_state
            reading.box = box_text(ms) if ms.text is not None and not ms.text_printing else None
            reading.demo = facts.mode == "battle" and is_demonstration(ms)
        return reading

    def _set_part(self, facts: Facts) -> None:
        """``Facts.part`` for a reading on a place of several parts (WP7.43): the part of the player's tile
        when two or more parts of the map are known to the memory (``PartsBook.word``), else left None."""
        if facts.data.get("intro") or self.explorer.parts is None:
            return
        s = facts.snapshot
        key = f"{s.map_group}.{s.map_num}"
        word = self.explorer.parts.word(self.explorer.maps.get(key), key, (s.x, s.y))
        if word:
            object.__setattr__(facts, "part", word)
            facts.data["part"] = word

    def _surf(self) -> bool:
        """The party can Surf (the parts' flag, set at each reading; WP7.64)."""
        return bool(getattr(self.explorer.parts, "surf", False))

    def _dark_seen(self, key: str) -> frozenset | None:
        """While the place is dark (``tilemap.flash_level`` read now), the tiles of ``key`` seen so far, which the
        planner's walks keep to (WP7.62); None when it is lit."""
        return self.explorer.dark_seen(key, bool(flash_level(self.bridge, self.profile)))

    def _tilemap_for(self, facts: Facts) -> TileMap | None:
        if self._reading is not None and self._reading[0] is facts:
            return self._reading[1]
        return read_tilemap(self.bridge, self.profile, facts.mode_state)

    # --- the turn loop --------------------------------------------------------------

    def _note_switches(self, facts: Facts, tm: TileMap | None) -> None:
        """Floor switches that went down while the player watched, and the ground that opened with them (WP7.79). Asked
        after every press and at every observation. With those seen since the player came here: a boulder on a switch
        hides it (``TileMap.switches`` holds it no more)."""
        if tm is None:
            return
        key = f"{facts.snapshot.map_group}.{facts.snapshot.map_num}"
        tiles = self.explorer.switches_here(key) | tm.switches
        ground = read_ground(self.bridge, self.profile, facts.mode_state) if tiles else None
        if ground is not None and ground.key == key:
            self.explorer.note_switches(key, switch_pressed(self.bridge, self.profile, tiles), ground.rows)

    def _note_ground(self, facts: Facts, key: str) -> None:
        """The current map's blocks for the visit's ledger (WP7.81, ``localledger.LocalLedger.note``)."""
        m = self.explorer.maps.get(key)
        ground = read_ground(self.bridge, self.profile, facts.mode_state) if m is not None else None
        if ground is not None and ground.key == key:
            self.explorer.ledger.note(m, ground.rows, self.explorer.acts)

    def _ledger(self, key: str, x: int, y: int, ways, free: bool) -> dict[str, Any] | None:
        """``Observation.ledger`` (WP7.81): the target line and the untried lists as they are under ``local_ledger``,
        or None when they are the plain ones. Asked after ``last_target`` is found; changes none of the plain texts."""
        m = self.explorer.maps.get(key)
        view = self.explorer.ledger.view(self.explorer, m, (x, y), ways, self.last_target, free) if m is not None else None
        if view is None:
            return None
        return {"why": view["why"], "target_text": view["target"].text if free else None,
                "untried_text": self.explorer.untried_text(key, x, y, None, view),
                "untried_reach_text": self.explorer.untried_text(key, x, y, ways, view)}

    def _refresh_parts(self) -> None:
        """The parts follow the objects standing now (WP7.55): read them again at the next use."""
        if getattr(self.explorer.parts, "refresh", None) is not None:
            self.explorer.parts.refresh()

    def observe(self) -> Observation:
        self._refresh_parts()          # the objects standing, read once per observe (WP7.55)
        facts, cleared = self.executor.facts()
        self.tracker.update(facts.milestones_now)
        if cleared:
            self.status_clock.see(facts.party, self.events.acts)
        data = dict(facts.data)
        data["retry_unresolved"] = not cleared
        last = self.executor.last_settle
        data["settled"] = last.how if (last is not None and self.executor.settled) else None
        tm = self._tilemap_for(facts)
        self._note_switches(facts, tm)
        s = facts.snapshot
        key = f"{s.map_group}.{s.map_num}"
        explored = untried = None
        self.last_reach_texts = (None, None)
        self._last_ways = None
        self.last_target = None
        self.target_shown = False
        self._target_at = None
        self.last_route_text = None
        ledger = None
        novelty = None      # a battle is not part of the area rule: what it met waits for the next set
        intro = bool(facts.data.get("intro"))    # nor is the new-game intro, before any map (WP7.40)
        if facts.mode != "battle" and not intro:
            explored = self.explorer.text(key, s.x, s.y)
            ways = self._ways.read(self.bridge, self.profile, key, (s.x, s.y), self._dark_seen(key), self._surf()) if explored is not None else None
            self._last_ways = (key, s.x, s.y, ways)      # for spot_of's way marks (WP8.20)
            if ways is not None:          # the ground walkable now, before the texts that follow ways (WP7.76)
                self.explorer.here_reach = (key, s.x, s.y, frozenset(ways.tiles))
            self.explorer.left = (key, s.x, s.y, read_left(self.bridge, self.profile, self.explorer, key, (s.x, s.y), ways))
            untried = self.explorer.untried_text(key, s.x, s.y)
            self.last_reach_texts = (self.explorer.text(key, s.x, s.y, ways), self.explorer.untried_text(key, s.x, s.y, ways))
            free = facts.mode == "overworld" and facts.mode_state.detail in _FREE
            self.last_target = self.explorer.target(key, s.x, s.y, ways, count=free)
            self.target_shown = free
            self._target_at = (key, s.x, s.y) if free else None
            if not free and self.last_target is not None:
                data["target_not_shown"] = self.last_target.text   # logged; the model is not free to walk (WP7.24)
            ledger = self._ledger(key, s.x, s.y, ways, free)
            self.last_route_text = self.explorer.route_text(key)
            novelty, self._novelty = frozenset(self._novelty), set()
        self.last_map_memory_text = None if tm is None else render(tm, self.explorer.map_notes(key), style=self.map_style)
        extra: dict[str, Any] = {}
        if _REACH_FIELDS:
            extra.update(zip(("explored_reach_text", "untried_reach_text"), self.last_reach_texts))
        if _MAP_MEMORY_FIELD:
            extra["map_memory_text"] = self.last_map_memory_text
        if _TARGET_FIELD:
            extra["target_text"] = self.target_text
        if _ROUTE_FIELD:
            extra["route_text"] = self.last_route_text
        self.last_events_text = self.events.text()
        if _EVENTS_FIELD:
            extra["events_text"] = self.last_events_text
        if _ASKED_FIELD:
            extra["asked_text"] = self.events.asked_text()
        if cleared or self.last_story_mark is None:
            flags, _ = read_story_bytes(self.bridge, self._flags)
            self.last_story_mark = story_mark(flags, facts, self.tracker.all_true(), self.profile)
        if _MARK_FIELD:
            extra["story_mark"] = self.last_story_mark
        team, opposing = self._team.update(facts)
        shown_facts = facts_text(facts, self.status_clock.ages(self.events.acts))
        switch_line = switch_facts_line(tm) if facts.mode != "battle" else None    # WP7.74: RAM, so in the facts
        if switch_line and "\nMode: " in shown_facts:
            shown_facts = shown_facts.replace("\nMode: ", f"\n{switch_line}\nMode: ", 1)
        if facts.mode != "battle" and not (facts.data.get("travel") or {}).get("strength") and strength_usable(facts) \
                and (here := self.explorer.maps.get(key)) is not None \
                and any(p.word == BOULDER_WORD and not p.gone for p in here.people.values()) and "\nMode: " in shown_facts:
            shown_facts = shown_facts.replace("\nMode: ", f"\n{STRENGTH_OFF_WORDS}\nMode: ", 1)      # WP7.77
        self._observed = (facts.mode, shown_facts)
        self._observe_data = data       # WP8.53 to WP8.55
        self._see_move_screen(facts)    # WP7.91
        self._decision_data = facts.data                         # WP8.52
        dialog = facts.dialog_text
        if self.menu_choice and cleared:
            menu = self.executor.menu_reading().menu     # the same frame as the facts: nothing stepped since
            if menu is not None:
                dialog = choice_text(menu, types=self.choice_types)
        if self.executor.naming and dialog and facts.mode_state is not None \
                and facts.mode_state.detail == "naming_screen":
            dialog += "\n" + TYPE_NAME_LINE    # where the name is typed (the app's first real game, Dec 14, 2026)
        self.transcript.see_prompt(facts.data, dialog, self.events.acts)   # WP8.52: move types shown
        return Observation(
            screenshot=self.bridge.frame(),
            mode=facts.mode,
            facts_text=shown_facts,
            dialog_text=dialog,
            facts=data,
            location=facts.location,
            progress=facts.progress,
            map_text=None if tm is None else render(tm, style=self.map_style),
            explored_text=explored,
            novelty=novelty,
            untried_text=untried,
            ledger=ledger,
            team=team,
            opposing=opposing,
            hud=self._hud_of(facts),
            episode=self._episode(facts.mode),
            free=facts.mode == "overworld" and facts.mode_state.detail in _FREE and not intro,
            **extra,
        )

    @property
    def target_text(self) -> str | None:
        """The exploration target's line of the last ``observe`` (``Explorer.target``) as the model is
        shown it, or None: also None while the player is not free to walk (a question, a menu, a text
        box: WP7.24), when the line is only in the facts data as ``target_not_shown``."""
        return self.last_target.text if self.last_target is not None and self.target_shown else None

    def _explore_target(self, facts: Facts) -> Target | None:
        """The target an ``Explore`` walks to, with the player as ``facts`` read them (settled and free):
        the target line of the last ``observe`` while the player still stands where it was read (so the
        explore goes where the line the model was shown said), else the target finder's answer from here,
        asked without counting (``Explorer.target(..., count=False)``). Reads RAM only; no frame passes."""
        s = facts.snapshot
        key = f"{s.map_group}.{s.map_num}"
        if self._target_at == (key, s.x, s.y):
            target = self.last_target
        else:
            ways = self._ways.read(self.bridge, self.profile, key, (s.x, s.y), self._dark_seen(key), self._surf())
            target = self.explorer.target(key, s.x, s.y, ways, count=False)
        return None if target is not None and target.kind == "nothing" else target   # nothing to walk to (WP7.89)

    def recap_points(self, record: dict, state=None) -> tuple[list, dict]:
        """What the game says happened by one logged turn record, for the core's recaps of earlier play
        (WP8.34): ``harness.gen3.recap.recap_points``, a pure function of the record and the state it
        returned for the record before. Reads no RAM, so a recap built from a log afterwards agrees."""
        return _recap_points(record, state)

    def place_of(self, text: str) -> str | None:
        """The location label a text (a goal) points at, or None (``Explorer.place_of``): the place
        where a coordinate in it is the tile of a door, stairs, exit mat, sign, person or thing the
        exploration memory holds; the current place when it holds one there. Reads RAM only (the
        player's map); no frame passes."""
        group, num = self._flags.map_id()
        return self.explorer.place_of(f"{group}.{num}", text)

    def spot_of(self, text: str, about: str | None = None, written: str | None = None,
                reach: bool = False) -> str | None:
        """What is, right now, at the coordinates a text (a goal) names, in the place the player is in
        (``spots.py``, WP7.26), or None (no coordinates, no tile map: a battle, a menu). ``about``: the
        location label the goal was stamped with (``GoalStamp.about``), when the caller has one; the
        sentence then leads with that place when it is another one (WP7.28). ``written``: the location
        label of the turn the goal was written in (``GoalStamp.place``); when it is another place and
        nothing ties the goal to a place, the sentence says the coordinates were written there instead
        of describing the current place's plain tiles (WP8.19). ``reach``: the core shows the planner's
        marks (the ``pathfinder`` switch), so a coordinate of the current place gets the explored text's
        mark of the way to it, "no way found from here" or "N steps from here" (WP8.20), from the
        walks the last ``observe`` read. With ``reach``, a text with no coordinates that names a place every known way
        to which leads past a stop that turns everybody back says what stops it (WP7.83). From the last settled reading and the exploration memory only;
        reads nothing, no frame passes."""
        from harness.gen3.spots import Spotter, spot_text
        reading = self._reading
        if reading is None or reading[1] is None:
            return None
        s = reading[0].snapshot
        key = f"{s.map_group}.{s.map_num}"
        last = getattr(self, "_last_ways", None)
        ways = last[3] if reach and last is not None and last[:3] == (key, s.x, s.y) else None
        cached = self.__dict__.get("_spotter")
        if cached is None or cached[0] is not reading or cached[1] is not ways:
            cached = self._spotter = (reading, ways, Spotter(self.explorer, key, reading[1], self.profile, ways))
        note = spot_text(text, cached[2], about, written)
        places = getattr(self.executor, "places", None)
        if note is None and reach and places is not None:
            note = places.shut_place_note(text, key)           # WP7.83: the goal's place lies past a stop that holds
        return note

    def entries_note(self, entries: list[tuple[str, str | None]]) -> str | None:
        """Where the boulders of this place were last seen, when a shown memory entry gives a boulder of it another
        tile (``spots.boulders_note``, WP7.80). From the memory and the last reading only; no frame passes."""
        from harness.gen3.spots import boulders_note
        reading = self._reading
        if reading is None or reading[1] is None:
            return None
        s = reading[0].snapshot
        return boulders_note(self.explorer.maps.get(f"{s.map_group}.{s.map_num}"), (s.x, s.y), entries)

    def goal_evidence(self, text: str, about: str | None = None, turns_ago: int | None = None) -> dict[str, list[str]]:
        """The goal ladder's evidence about a goal (``evidence.goal_evidence``; WP8.18): what happened in
        the game in the last ``turns_ago`` turns, what stopped the player or came back the same here and
        in the goal's place, and the names the memory holds. Reads the memories and the map id only; no
        frame passes."""
        return goal_evidence(self, text, about, turns_ago)

    def person_evidence(self, text: str, acts_since: int, quote: bool = True) -> str | None:
        """A sentence on the person ``text`` names by a label the game printed (or a battle's name), when the
        player talked to them in one of the last ``acts_since`` acts, that is after ``text`` was written
        (``Explorer.person_since``; WP7.74, switch ``person_check``); ``quote``: with what they said (the core
        passes ``dialog_text``). None otherwise. Reads the memory only."""
        if not isinstance(acts_since, int) or acts_since <= 0:
            return None
        return self.explorer.person_since(text, acts_since, quote=quote)

    def act_clock(self) -> int:
        """The adapter's act clock (``Explorer.acts``): one per act, for dating what the core wrote (WP7.74)."""
        return self.explorer.acts

    def claim_evidence(self, text: str, written: str | None = None, about: str | None = None) -> dict[str, Any] | None:
        """What the exploration memory shows about the place a negative claim of the model is about
        (``claims.claim_evidence``; WP8.38): ``{"places", "open", "clauses"}``, or None when the memory knows
        none of the places. Reads the memory, the map id and the walks the last ``observe`` read (for the
        player's place, WP8.50); no frame passes."""
        group, num = self._flags.map_id()
        key = f"{group}.{num}"
        # the unseen sides of the player's place are judged from the walks the explored text used (WP8.50)
        last = getattr(self, "_last_ways", None)
        reading = self._reading
        ways = None
        if last is not None and last[0] == key and reading is not None:
            s = reading[0].snapshot
            if last[:3] == (key, s.x, s.y):
                ways = last[3]
        return _claim_evidence(self.explorer, key, text, written, about, ways)

    def goal_candidates(self, *, target: str | None, asked: str | None, untried: str | None,
                        location: str | None, prompt_text: str, reach_text: bool) -> list[dict[str, Any]]:
        """The goal menu's candidates (``goal_menu.goal_candidates``; WP8.28): goal sentences made from the
        target line, the asked line and the untried list a prompt showed, each with the exact string it was
        made from. Reads only those texts, and from the memory how big the place is (``is_small_room``, WP8.59):
        nothing from the game, no frame passes."""
        here = next((m for m in self.explorer.maps.values() if m.name == location), None)
        return goal_candidates(small_room=here is not None and is_small_room(here.width, here.height, here.closed),
                               target=target, asked=asked, untried=untried, location=location,
                               prompt_text=prompt_text, reach_text=reach_text)

    def journey_from_here(self, to: str) -> dict[str, Any] | None:
        """A go_to trip's place seen from here (WP8.47; ``Adapter.journey_from_here`` in ``interfaces.py``): what
        a go_to to ``to`` sent now would aim at, in the words its result would use (``PlaceGuide.resolve`` and
        ``next_place``, as ``Executor._go`` does). The next place is the one the exit ``Executor._go`` would take leads
        to, chosen by the same rule (``actions.choose_exit``: of the links with the fewest exits to go, the exit
        reached in the fewest steps, keeping off stops), so the line never names one room while the go_to takes
        another (WP8.48); it is None (not named) while the player is not free in the field, where that walk is not
        determined, or when no exit can be reached. From the last settled reading, the map as it is in RAM and the
        memory; no frame passes."""
        reading = self._reading
        places = getattr(self.executor, "places", None)
        if reading is None or places is None or reading[0].data.get("intro"):
            return None
        s = reading[0].snapshot
        here = f"{s.map_group}.{s.map_num}"
        res = places.resolve(to, here)
        if res.outcome == "here":
            return {"arrived": True, "known": True, "left": 0, "next": None}
        if res.outcome != "go" or not res.options:
            return {"arrived": False, "known": False, "left": None, "next": None}
        left = res.options[0][0]       # fewest exits first, each count including the exit itself
        link = self._go_exit(res.options, here, s) if left > 1 else None
        return {"arrived": False, "known": True, "left": left,
                "next": places.short(here)(places.node_name(link.dest_node)) if link is not None else None}

    def _go_exit(self, options, here: str, snapshot) -> Any:
        """The link a go_to sent now would take (``Executor._go``: ``choose_exit`` over the map in RAM, keeping off
        the memory's stops and the objects not loaded), or None while the player is not free in the field or no
        exit can be reached. Reads RAM only."""
        if self._target_at != (here, snapshot.x, snapshot.y):
            return None
        from harness.gen3 import pathfind
        from harness.gen3.actions import choose_exit
        try:
            terrain = pathfind.read_terrain(self.bridge, self.profile)
            terrain.seen = self._dark_seen(here)
            terrain.soft = pathfind.read_unloaded(self.bridge, self.profile)
            best = choose_exit(terrain, (snapshot.x, snapshot.y), terrain.player_elevation, options,
                               tuple(self.explorer.active_stops(here)))
        except Exception:  # noqa: BLE001 - a line that cannot be made true names no next place
            return None
        return None if best is None else best[2]

    def game_knowledge(self, words: Sequence[str] = (), tokens: int = KNOWLEDGE_TOKENS,
                       foe_line: bool = True) -> str | None:
        """The section "What you have learned in this game" (``Learned.text``, WP8.33), or None when nothing
        is known yet or no map is loaded. ``words``: the texts of the goals (the core passes the goals and side
        goals), which put what shares a word with them first; ``tokens``: about how long it may be. ``foe_line``
        False leaves out the line on the foe now on the field (WP8.52: the core passes it when the matchup line
        rendered in the same prompt). From the last settled reading and the memories only; reads nothing, no frame
        passes."""
        reading = self._reading
        if reading is None or reading[0].data.get("intro"):
            return None
        s = reading[0].snapshot
        here = f"{s.map_group}.{s.map_num}"
        try:
            hops = self.executor.places.hops_from(here)
        except Exception:  # noqa: BLE001 - distances only order the places
            hops = {}
        return self.learned.text(self.explorer, here, self.events.acts, words, tokens, hops,
                                 asked=self.events.asked_text(), stop_words=self.explorer.stop_words,
                                 **({} if foe_line else {"foe_line": False}))

    # --- WP8.53 to WP8.55 ---

    def _after_act_records(self, records: Sequence[Any], result: ActResult) -> None:
        """The move-list picks of this act and the remedy record's view of it. Never fails the act."""
        try:
            self.last_menu_picks = _menu_picks(records)
        except Exception:  # noqa: BLE001 - a record is help, never a reason to lose the act
            self.last_menu_picks = []
        if not records:
            return
        try:
            start, end = records[0].before.data, records[-1].after.data
            readings = [f.data for r in records for f in (r.before, r.after)]
            presses = [(getattr(r.button, "value", r.button), r.before.data, self._faced(r.before))
                       for r in records if not r.auto and getattr(r.button, "value", r.button) == "A"]
            self.remedies.end_act(start, end, readings, presses, result.seen_text, result.feedback,
                                  self._talked_to(), self.events.acts)
        except Exception:  # noqa: BLE001
            pass

    def _faced(self, facts: Facts) -> dict[str, Any] | None:
        """What the exploration memory holds on the tile the player faces at ``facts``: ``{"category",
        "words"}`` or None."""
        s = facts.snapshot
        step = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}.get(str(s.facing).lower())
        m = self.explorer.maps.get(f"{s.map_group}.{s.map_num}")
        if step is None or m is None:
            return None
        tile = (s.x + step[0], s.y + step[1])
        for p in m.people.values():
            if (p.x, p.y) == tile and not p.gone:
                return {"category": p.category, "words": p.word}
        reading = self._reading            # the act's last reading: its screen, when on the same map
        tm = reading[1] if reading is not None else None
        r = reading[0].snapshot if reading is not None else None
        if tm is not None and r is not None and (r.map_group, r.map_num) == (s.map_group, s.map_num):
            i, j = tile[0] - tm.left, tile[1] - tm.top
            if 0 <= j < len(tm.rows) and 0 <= i < len(tm.rows[j]):
                return {"category": None, "words": None, "ground": tm.rows[j][i]}
        return None

    def _talked_to(self) -> str | None:
        """Who the player talked to in this act (a conversation that ended in it, else one that began), as
        "the woman at (3,5)" or a name the memory has; None for none or a thing."""
        ends = [(k, lid) for k, lid, _ in self.explorer.talks_done] + list(self.explorer.talks_begun)
        for key, lid in reversed(ends):
            m = self.explorer.maps.get(key)
            p = m.people.get(lid) if m is not None else None
            if p is None or p.category == "thing":
                continue
            who = self.explorer.speaker_of(key, lid)
            return f"{who} at ({p.x},{p.y})" if who else f"the {p.word} at ({p.x},{p.y})"
        return None

    def catch_facts(self, words: Sequence[str] = (), turn: int | None = None) -> dict[str, Any] | None:
        """What the player has and has caught, for a wild battle under a catch goal (WP8.53; ``catchfacts.py``):
        ``{"lines", "cases", "goals", "foe", "party", "screen", "facts_text", "facts_text_record"}`` or None.
        ``facts_text`` is the last observation's facts with the lines after the opponent and active lines;
        ``facts_text_record`` the same after the battle record's lines (shown when that switch is on too). Ask
        after ``battle_record`` (it fixes the battle's goals). Reads memory only; no frame passes."""
        data, observed = self._observe_data, self._observed
        rec = self.wild_record
        if data is None or observed is None or observed[0] != "battle" or rec.current is None:
            self._catch_battle = None
            return None
        key = (rec.current.get("act"), rec.current.get("place"))
        first = self._catch_battle != key
        self._catch_battle = key
        names = list((getattr(self.profile, "species_names", None) or {}).values())
        out = _catch_lines(data, rec, list(words), names, self.events.acts, turn, first)
        if not out:
            return None
        record_lines, _ = rec.text(list(words), self.events.acts, turn)
        out["facts_text"] = with_lines(observed[1], out["lines"])
        out["facts_text_record"] = with_lines(observed[1], [*record_lines, *out["lines"]])
        return out

    def menu_picks(self) -> list[dict[str, Any]]:
        """The move-list picks of the last act (WP8.54; ``menupicks.picks``). Reads memory only."""
        return list(self.last_menu_picks)

    def menu_now(self) -> dict[str, Any] | None:
        """The move decision on the screen of the last ``observe`` (WP8.54; ``menupicks.menu_now``)."""
        return _menu_now(self._observe_data)

    def remedy_record(self, words: Sequence[str] = (), turn: int | None = None) -> dict[str, Any] | None:
        """The line of the last healing the player saw work at a heal decision (WP8.55; ``RemedyRecord.text``),
        with what decided it, or None. Asked on every prompt (it also learns which goals are about healing).
        Reads memory only; no frame passes."""
        return self.remedies.text(list(words), self._observe_data, turn)

    # --- end WP8.53 to WP8.55 ---

    def progress_record(self) -> dict[str, Any] | None:
        """What the player opened with a boulder before, where that bears on the last ``observe`` (WP8.60;
        ``ProgressRecord.text``): ``{"here", "standing", "why_not"}``, or None in battle and where the record has
        nothing. Reads RAM (the blocks of the last reading, the boulders' tiles) and memory only; no frame
        passes."""
        reading = self._reading
        if reading is None or reading[0].data.get("intro") or reading[0].mode == "battle" \
                or reading[0].mode_state.detail == "quest_log":
            return None
        facts, tm = reading
        s = facts.snapshot
        key = f"{s.map_group}.{s.map_num}"
        last = getattr(self, "_last_ways", None)
        ways = last[3] if last is not None and last[:3] == (key, s.x, s.y) else None
        objects = getattr(self.explorer.parts, "objects", None)
        standing = objects.boulders(key) if objects is not None else {}
        screen = {t.local_id for t in tm.things} if tm is not None else set()
        ground = self.executor.ground
        rows = ground.last(key)
        if rows is None:                               # nothing read yet since a state was loaded
            read = read_ground(self.bridge, self.profile, facts.mode_state)
            rows = read.rows if read is not None and read.key == key else None
        return self.progress.text(
            key, rows, self.events.acts,
            reach=lambda t: ways is not None and tuple(t) in ways.tiles,
            boulder=lambda i: (standing[i][0], i in screen) if i in standing else None)

    # --- WP7.91: the player's own record with its moves, where a move is learned or forgotten ------------------

    def _move_act(self, start: dict[str, Any] | None, end: dict[str, Any] | None,
                  transcript: dict[str, Any] | None, result: ActResult) -> None:
        """Feed the move record one act, as ``MoveRecord.from_log`` reads a turn record: the act's attributed uses
        (the transcript's record of the act) against the party at its start, then what changed from its first to
        its last reading. Never fails the act."""
        try:
            if (result.details or {}).get("quest_log"):
                return
            if isinstance(transcript, dict) and not transcript.get("excluded") and transcript.get("battles"):
                n = transcript["battles"][0]
                b = self.transcript.battles.get(n) or {}
                battle = ((transcript.get("act") or [None])[0], n)
                self.move_ledger.add_uses(battle, transcript.get("uses") or (), start,
                                          trainer=bool(b.get("trainer")), turn=self._move_turn)
            self.move_ledger.end_act(start, end, result.seen_text, self._move_turn,
                                     whited_out=whited_out_text(result.seen_text))
            box = learning_box(result.seen_text)
            if box is not None:
                self._learning = box
        except Exception:  # noqa: BLE001 - a record is help, never a reason to lose the act
            pass

    def _see_move_screen(self, facts: Facts) -> None:
        """The learn box on the screen of this ``observe`` and, on the move to forget, whose summary it is (from
        the summary screen's own copy of the Pokémon: personality and OT id)."""
        self._forget_member = None
        try:
            box = learning_box([facts.mode_state.text or ""])
            if box is not None:
                self._learning = box
            if facts.mode_state.detail == "forget_move":
                ptr = self.bridge.read32(self.profile.symbol("sMonSummaryScreen"))
                if ptr >> 24 == 0x02:
                    from harness.gen3.mode import SUMMARY_MON
                    personality, ot_id = struct.unpack("<II", self.bridge.read_range(ptr + SUMMARY_MON, 8))
                    self._forget_member = f"{personality}:{ot_id}"
        except Exception:  # noqa: BLE001
            self._forget_member = None

    def move_record(self, scope: str = "game", battles: int = 4, turn: int | None = None) -> dict[str, Any] | None:
        """The player's own record with the moves of the Pokémon learning or forgetting a move, while the last
        ``observe`` shows such a decision (WP7.91; ``MoveRecord.text``): ``{"lines", "member", "nick", "to_learn",
        "screen", "scope", "facts_text"}``, ``facts_text`` being that observation's facts block with the lines at
        its end; None elsewhere. ``turn`` is the core's turn (the act that follows is stamped with it). Asked on
        every prompt; shown only under ``move_record``. Reads memory only; no frame passes."""
        if turn is not None:
            self._move_turn = turn
        out = self.move_ledger.text(self._observe_data, self._learning, scope=scope, battles=battles,
                                    member=self._forget_member)
        if out is None or self._observed is None:
            return None
        out["facts_text"] = "\n".join([self._observed[1].rstrip(), *out["lines"]])
        return out

    def battle_record(self, words: Sequence[str] = (), turn: int | None = None) -> dict[str, Any] | None:
        """The record of the player's own wild battles for this prompt (WP8.45; ``BattleRecord.text``):
        ``{"lines", "goal", "facts_text"}`` while the last ``observe`` was in a wild battle the record keeps and
        ``words`` (the pinned goals, goals and side goals) hold a goal about catching and there is something to
        say; ``facts_text`` is that observation's facts block with the lines right after the opponent and active
        lines. None otherwise. Asked on every prompt (it also fixes whether a battle going on began while
        catching). Reads memory only; no frame passes."""
        lines, goal = self.wild_record.text(list(words), self.events.acts, turn)
        observed = self._observed
        if not lines or observed is None or observed[0] != "battle":
            return None
        return {"lines": lines, "goal": goal, "facts_text": with_lines(observed[1], lines)}

    # --- WP8.52: the battle transcript and the matchup line ---------------------------------------------

    def _ensure_moves(self) -> None:
        """The ROM's move table for the transcript (read once, on the first act)."""
        if self.transcript.moves is None:
            try:
                self.transcript.moves = MoveTable.from_rom(self.bridge, self.profile)
                self.transcript._derived = None
            except Exception:  # noqa: BLE001 - classes only label the log
                self.transcript.moves = MoveTable()

    def matchup_line(self, channels: Sequence[str] = ("dialog",)) -> dict[str, Any] | None:
        """The record line of stage 1 (``matchup_record``; WP8.52, ``transcript.BattleTranscript.matchup``) for
        the last ``observe``: ``{"line", "anchor", "cited", "legal", "why_not", ...}`` at the battle's action menu
        and move list (``line`` None with ``why_not`` when it is not shown), None at any other reading. For each
        current legal move of the active Pokémon in menu order, the explicit effect messages the model was shown
        after that species' earlier uses of it on this foe species, with the use counts. ``channels``: the ways
        the prompt shows text and pictures (``dialog``, ``screenshot``), for the type words. Reads RAM (the
        disable structure) and memory only; no frame passes."""
        data = self._decision_data
        if not isinstance(data, dict) or data.get("mode") != "battle" \
                or data.get("mode_detail") not in ("battle_action_menu", "battle_move_menu"):
            return None
        self._ensure_moves()
        try:
            disable = self.bridge.read_range(self.profile.symbol("gDisableStructs"), 0x1C)
        except Exception:  # noqa: BLE001 - legality without the disable structure: PP only
            disable = None
        legal = legal_moves(data, disable, self.transcript.moves)
        out = self.transcript.matchup(data, legal, self.events.acts, channels)
        moves = self.transcript.moves
        damaging = [m for m in legal if moves is not None and (moves.power(m) or 0) > 0]
        counts = out.get("counts") or {}
        bad = [m for m in damaging if any(k in counts.get(m, {}) for k in ("weak", "none"))]
        out["damaging"] = damaging
        # the P1 strata (design section 4): S a legal damaging move with a delivered super message; W not S, one
        # with a weak or no-effect message and another damaging move with neither
        out["stratum"] = ("S" if any("super" in counts.get(m, {}) for m in damaging)
                          else "W" if bad and len(bad) < len(damaging) else None)
        anchor = None
        if self._observed is not None:
            for row in self._observed[1].split("\n"):
                if row.startswith("Opponent") or row.startswith("Your active Pokémon:"):
                    anchor = row
        out["anchor"] = anchor
        return out

    def goal_tie(self, goal_text: str, about: str | None = None, go_to: bool = True) -> dict[str, Any] | None:
        """One line tying a goal to something the player can reach (WP8.46; ``goal_tie.tie``): ``{"kind",
        "line", "target"}`` (``line`` without the words for whose goal it is, which the core adds), or None. Only
        while the last ``observe`` found the player free in the field, with the walks it read from where the
        player stands. ``about``: the place the goal's tag names (``GoalStamp.about``), when known. The grass
        line needs a text the player saw outside battle that ties wild Pokémon to grass (the clue watch's texts,
        WP8.39). ``go_to``: the model may send a go_to (the core passes the ``pathfinder`` switch); without it the
        lines give the exits only (WP8.48). Reads the memories only; no frame passes."""
        reading = self._reading
        if reading is None or reading[0].data.get("intro") or self._target_at is None:
            return None
        s = reading[0].snapshot
        key = f"{s.map_group}.{s.map_num}"
        last = getattr(self, "_last_ways", None)
        if self._target_at != (key, s.x, s.y) or last is None or last[:3] != (key, s.x, s.y):
            return None
        return _goal_tie(self.explorer, self.executor.places, key, (s.x, s.y), last[3], goal_text, about,
                         [row[0] for row in self.clues.rows()], go_to=go_to)

    def label_now(self, label: str) -> str:
        """A location label as this adapter writes it today (``facts.place_label``): a label written
        before WP7.13 (``Pallet Town - Player's House 1F``) becomes ``Pallet Town - your house 1F``;
        any other text comes back unchanged. For the core to match place notes and stamps saved
        under an old label."""
        return place_label(label)

    def _episode(self, mode: str) -> str | None:
        """The label of the battle going on, one per battle; None outside battle.
        Taken from settled readings (``observe``) only, so it never steps the emulator."""
        if mode != "battle":
            self._in_battle = False
            return None
        if not self._in_battle:
            self._in_battle = True
            self._battles += 1
        return f"battle {self._battles}"

    def claim_test_offer(self, text: str, written: str | None = None, about: str | None = None) -> dict[str, Any] | None:
        """What the negative claim ``text`` could be tested by (``claimtest.offer``; WP8.43): ``{"what",
        "reached", "target"}``, or None. Only while the player is free to walk (the walks are those the last
        ``observe`` read from where the player stands). Reads the memory only; no frame passes."""
        reading = self._reading
        if reading is None or reading[0].data.get("intro") or self._target_at is None:
            return None
        s = reading[0].snapshot
        key = f"{s.map_group}.{s.map_num}"
        last = getattr(self, "_last_ways", None)
        if last is None or last[:3] != (key, s.x, s.y) or last[3] is None or self._target_at != (key, s.x, s.y):
            return None
        return _claim_test_offer(self.explorer, key, (s.x, s.y), last[3], text, written, about)

    def _claim_test_step(self, facts: Facts, target: dict[str, Any]) -> tuple[str, Any]:
        """The next leg of a claim's test from where ``facts`` (settled, free) put the player
        (``claimtest.step``). Reads RAM only; no frame passes."""
        s = facts.snapshot
        key = f"{s.map_group}.{s.map_num}"
        ways = self._ways.read(self.bridge, self.profile, key, (s.x, s.y), self._dark_seen(key), self._surf())
        return _claim_test_step(self.explorer, key, (s.x, s.y), ways, target)

    def act(self, presses: Sequence[Action], *, auto_advance_text: bool = False,
            walk_around: WalkAround | None = None, explore: bool | None = None,
            claim_test: Any = None) -> ActResult:
        self.explorer.begin_act()
        self.events.begin_act()
        self.learned.begin_act()
        self.transcript.begin_act(self._reading[0].data if self._reading is not None else None)   # WP8.52
        turns_before = self._battle_turns()
        maps_before = set(self._arrivals)                                     # WP5.9: maps known before
        start_data = self._reading[0].data if self._reading is not None else None
        rematch_before = self._rematches()
        scenes_before = self._scene_vars()
        defeats_before = self._defeat_flags()
        obstacle_stamp = self._obstacle_begin()                               # WP7.90
        result, details, records = self.executor.run(presses, auto_advance_text=auto_advance_text,
                                                     walk_around=walk_around, explore=explore,
                                                     claim_test=claim_test)
        self._ensure_moves()
        transcript = self.transcript.end_act(self.executor.last_occurrences, self.events.acts)   # WP8.52
        if transcript is not None:      # logged by the core as extra["transcript"]
            details = {**details, "transcript": transcript}
            result = dataclasses.replace(result, details=details)
        end_data = self._reading[0].data if self._reading is not None else None
        self._move_act(start_data, end_data, transcript, result)       # WP7.91
        if details.get("quest_log"):
            # WP7.75: an act that met the quest log's replay ("Previously on your quest"): its readings are a copy of
            # earlier moments, so no event, ledger, visit, scene or same-text note is taken from them (Terra T14447's
            # bag swap had stood as an event of 51 items gained for 250 turns). Milestones stay latched as they were.
            self.last_details = details
            self._battle_watch.take()
            return result
        self.events.end_act(result.seen_text, self.executor.last_text_modes)
        self.wild_record.end_act(result.seen_text, self.events.acts)
        self._after_act_records(records, result)       # WP8.54, WP8.55
        self.learned.end_act(result.seen_text, result.feedback, self.events.acts)
        self.learned.take_events(self.events.events)
        for record in records:      # the model's presses, then any auto-advance presses
            self.tracker.update(record.after.milestones_now)
        if whited_out_text(result.seen_text):
            self.progress.wiped()
        pushed = self.progress.take_log()
        if pushed is not None:                         # WP8.60: the log keeps each push and what it opened
            details = {**details, "progress": pushed}
            result = dataclasses.replace(result, details=details)
        tried = self._obstacle_end(details, obstacle_stamp)          # WP7.90
        if tried is not None:
            details = {**details, "obstacles": tried}
            result = dataclasses.replace(result, details=details)
        self.last_details = details
        note = self._sign_read_note(result.blocked_note)
        for same in (self._same_text_note(), self.explorer.same_sign_note()):
            if same:
                note = f"{note} {same}" if note else same
        talk = self._talk_feedback(result.feedback)
        reset = " ".join(x for x in (self._ready_again(rematch_before, self._rematches()),
                                     self._scenes_reset(scenes_before, self._scene_vars()),
                                     self._defeats_cleared(defeats_before, self._defeat_flags())) if x) or None  # WP7.74
        if reset:
            talk = f"{talk} {reset}" if talk else reset
            details = {**details, "scenes_reset": reset}
            result = dataclasses.replace(result, details=details)
        if talk != result.feedback:
            result = dataclasses.replace(result, feedback=talk)
        visit, replaces = self._visit_note(note)
        self.last_visit_note = (visit, replaces)
        if visit is not None:
            self.last_details = details = {**details, "visit_note": visit,
                                           **({"visit_note_replaces": replaces} if replaces else {})}
            result = dataclasses.replace(result, details=details)
        extra = {"visit_note": visit, "visit_note_replaces": replaces} if _VISIT_FIELDS else {}
        if _MOMENT_FIELD:
            extra["moment"] = self._moment(records, turns_before)
        if _MOMENTS_FIELD:
            extra["moments"] = self._moments(records, turns_before, maps_before)
        trigger = self._clue_trigger(result.seen_text, note)
        if _CLUE_FIELD:
            extra["clue_trigger"] = trigger
        self._find_save_moments(records, start_data, maps_before, result)     # WP5.9
        return dataclasses.replace(result, reflect=self._battle_watch.take(), blocked_note=note, **extra)

    _SIGN_NOTE = re.compile(r"(A sign (?:is in the way|is) at \((\d+),(\d+)\): signs cannot be walked onto\.)"
                            r"(?: Press A while facing it to read it\.| It can be read from [^.]*\.)")

    def _sign_read_note(self, note: str | None) -> str | None:
        """A blocked note on a sign the memory has read ends with the sign's text, not with how to read it (the app's
        first game, item 7: T179 was told "Press A while facing it to read it" of the Viridian City sign read at T155
        and T178, listed in "Signs read here")."""
        if not note or self._reading is None:
            return note
        s = self._reading[0].snapshot
        key = f"{s.map_group}.{s.map_num}"

        def told(m: re.Match) -> str:
            text = self.explorer.sign_read(key, (int(m.group(2)), int(m.group(3))))
            return m.group(0) if text is None else f'{m.group(1)} You have read it: "{text}".'
        return self._SIGN_NOTE.sub(told, note)

    def _rematches(self) -> tuple[str, bytes] | None:
        """(the current map's key, ``SaveBlock1.trainerRematches``: one byte per local id, set while that trainer is
        ready to battle again after a Vs Seeker, pret ``vs_seeker.c``) now; None when it cannot be read (WP7.74)."""
        try:
            group, num = self._flags.map_id()
            return f"{group}.{num}", self.bridge.read_range(self._flags.sb1() + SB1_TRAINER_REMATCHES,
                                                            MAX_REMATCH_ENTRIES)
        except Exception:  # noqa: BLE001 - a made-up bridge (tests)
            return None

    def _mark_rematches(self, key: str) -> None:
        """Mark each remembered person of the current map whose rematch byte is set (``Person.rematch``)."""
        m = self.explorer.maps.get(key)
        now = self._rematches()
        if m is None:
            return
        for lid, p in m.people.items():
            p.rematch = bool(now and now[0] == key and 0 <= lid < len(now[1]) and now[1][lid])

    def _ready_again(self, before, after) -> str | None:
        """"Ready for a rematch now: FISHERMAN WADE (fisherman) at (16,26)." for an act on one map in which rematch
        bytes went from clear to set (a Vs Seeker use; WP7.74: ten uses in Terra's game read only "the menu closed and
        you can move", and the people list kept "trainer, already beaten", T12212 to T12417). Names as the memory
        holds them; "1 trainer here" when it holds none."""
        if before is None or after is None or before[0] != after[0]:
            return None
        lids = [i for i, (a, b) in enumerate(zip(before[1], after[1])) if b and not a]
        if not lids:
            return None
        m = self.explorer.maps.get(after[0])
        names = []
        for lid in lids:
            p = m.people.get(lid) if m is not None else None
            names.append(f"{p.who} at ({p.x},{p.y})" if p is not None else "a trainer here")
        listed = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
        return f"Ready for a rematch now: {listed}."

    def _defeat_flags(self) -> dict[str, bool] | None:
        """Each ``FLAG_DEFEATED_*`` flag by name, set or not, read through the save block (WP7.74); None when it
        cannot be read."""
        try:
            names = getattr(self, "_defeat_flag_names", None)
            if names is None:
                flags = getattr(self.profile, "flags", None) or {}
                names = self._defeat_flag_names = sorted((n for n in flags if n.startswith("FLAG_DEFEATED_")),
                                                         key=lambda n: flags[n])
            return {n: bool(self._flags.flag(n)) for n in names} if names else None
        except Exception:  # noqa: BLE001 - a made-up bridge (tests)
            return None

    @staticmethod
    def _defeats_cleared(before, after) -> str | None:
        """"The game cleared its flags that you had defeated LORELEI, BRUNO, AGATHA and LANCE." for an act in which
        ``FLAG_DEFEATED_*`` flags went from set to clear (WP7.74). A white-out runs pret's ``EventScript_ResetEliteFour``
        (``DoWhiteOut``), which clears the Elite Four's flags; their rooms' doors open on load only while those
        flags are set. Terra lost at the League ten times and was told only "(6,2) is blocked now", with the event
        log still saying it had beaten Lorelei. The names are the flags' own."""
        if not before or not after:
            return None
        gone = [n[len("FLAG_DEFEATED_"):].replace("_", " ") for n, was in before.items() if was and not after.get(n)]
        if not gone:
            return None
        names = gone[0] if len(gone) == 1 else ", ".join(gone[:-1]) + " and " + gone[-1]
        return f"The game cleared its flags that you had defeated {names}."

    def _scene_vars(self) -> tuple[str, dict[str, int]] | None:
        """(the current map's key, the value of each ``VAR_MAP_SCENE_*`` var by name) now, read through the save
        block; None when it cannot be read (WP7.74)."""
        try:
            from harness.gen3.reader import VARS_START
            names = getattr(self, "_scene_var_ids", None)
            if names is None:
                names = self._scene_var_ids = {n: v for n, v in (getattr(self.profile, "vars", None) or {}).items()
                                               if n.startswith("VAR_MAP_SCENE_")}
            if not names:
                return None
            group, num = self._flags.map_id()
            vars_ = read_story_bytes(self.bridge, self._flags)[1]
            out = {}
            for n, v in names.items():
                i = (v - VARS_START) * 2
                if 0 <= i < len(vars_) - 1:
                    out[n] = vars_[i] | vars_[i + 1] << 8
            return f"{group}.{num}", out
        except Exception:  # noqa: BLE001 - a made-up bridge (tests)
            return None

    def _map_label(self, key: str) -> str:
        return place_label(self.profile.map_name(*(int(v) for v in key.split("."))))

    def _scenes_reset(self, before, after) -> str | None:
        """"When you entered Route 23, the game set its scene values for Victory Road - 1F, Victory Road - 2F and
        Victory Road - 3F back to 0." for an act that changed the map and in which ``VAR_MAP_SCENE_*`` vars of maps other
        than the one entered went from a value to 0 (WP7.74). Pret's ``Route23_OnTransition`` sets Victory Road's
        switch and boulder vars to 0 on every entry to Route 23; the Luna and Terra games walked there and back
        dozens of times and were told only "Since you were last here, (12,14..15) are blocked now". Only what the
        vars show: which places' values went back to 0, and where the player went; never what to do. Since WP7.77, where
        the memory's blocks show ground that had opened there and is blocked with the scene at 0: "When you entered
        Route 23, the game closed again what had opened in Victory Road - 1F: (12,14..15)."."""
        if before is None or after is None or before[0] == after[0]:
            return None
        group, num = (int(x) for x in after[0].split("."))
        here = self.profile.map_constant(group, num) or ""
        consts = {c[0]: c[1] for c in self.profile.maps.values()}
        places: list[str] = []
        closed: list[tuple[str, list[tuple[int, int]]]] = []
        for name, was in before[1].items():
            if not was or after[1].get(name, 0) != 0:
                continue
            rest = "MAP_" + name[len("VAR_MAP_SCENE_"):]
            const = next((c for c in sorted(consts, key=len, reverse=True) if rest == c or rest.startswith(c + "_")),
                         None)
            if const is None or const == here:
                continue
            label = place_label(consts[const])
            if label in places or any(label == p for p, _ in closed):
                continue
            keys = getattr(self, "_reset_keys", None)
            if keys is None:
                keys = self._reset_keys = {c[0]: f"{g}.{n}" for (g, n), c in self.profile.maps.items()}
            objects = getattr(getattr(self.explorer, "parts", None), "objects", None)
            if objects is not None and const in keys and hasattr(objects, "scenes_reset"):
                objects.scenes_reset([keys[const]])        # its parts as its scene at 0 gives them (WP7.76)
            shut = objects.closed_by_reset(keys[const]) if hasattr(objects, "closed_by_reset") and const in keys else []
            if shut:
                closed.append((label, shut))       # WP7.77: in plain words where the ground shows it
            else:
                places.append(label)
        told = closed_places_words(place_label(self.profile.map_name(group, num)), closed)
        if not places or told:
            return told
        names = places[0] if len(places) == 1 else ", ".join(places[:-1]) + " and " + places[-1]
        return (f"When you entered {place_label(self.profile.map_name(group, num))}, the game set its scene values "
                f"for {names} back to 0.")

    def _clue_trigger(self, seen: Sequence[str], blocked_note: str | None) -> dict[str, Any] | None:
        """Keep this act's texts and give its blocker (``ClueWatch.after_act``, WP8.39), from the last settled
        reading (place, names) and the memories; reads nothing, no frame passes. Never fails the act."""
        reading = self._reading
        if reading is None or reading[0].data.get("intro"):
            return None
        facts = reading[0]
        s = facts.snapshot
        try:
            self.clues.names([getattr(s, "player_name", None), getattr(s, "rival_name", None),
                              *party_names(facts.party)])
            return self.clues.after_act(self.explorer, seen, self.executor.last_text_modes, facts.location,
                                        f"{s.map_group}.{s.map_num}", blocked_note, self.events.acts,
                                        final=self.executor.last_final_box)
        except Exception as exc:  # noqa: BLE001 - a clue is help, never a reason to lose the act
            return {"kind": "error", "error": f"{type(exc).__name__}: {exc}", "words": []}

    def seen_texts(self) -> list[tuple[str, str, int, str | None, str | None]]:
        """The texts the player saw outside battle (``ClueWatch.rows``; WP8.39): (text, place, act clock of the
        latest sighting, who showed it, the object or sign it came from). Reads memory only."""
        return self.clues.rows()

    def _battle_turns(self) -> int:
        """``gBattleResults.battleTurnCounter`` now. Stale outside battle (kept from the last one)."""
        return self.bridge.read_range(self.profile.symbol("gBattleResults") + BATTLE_TURN_COUNTER, 1)[0]

    def _moment(self, records: Sequence[Any], turns_before: int) -> str | None:
        """The moment this act ended on (``ActResult.moment``, WP8.22), from its settled readings and RAM: a
        battle turn that played out (the turn counter rose, or a battle that started in the act has a turn
        behind it), a battle that ended, or a conversation with a person (not a thing) that ended with the
        player free again and did not show the same text as the last one with that person. None for anything else, for an act that pressed nothing, and around a battle the
        game plays by itself (the old man's, a Pokedude's)."""
        if not records:
            return None
        before, after = records[0].before, records[-1].after
        battle = [r for r in records if "battle" in (r.before.mode, r.after.mode)]
        if any(is_demonstration(f.mode_state) for r in battle for f in (r.before, r.after) if f.mode == "battle"):
            return None
        if after.mode == "battle":
            now = self._battle_turns()
            played = now > turns_before if before.mode == "battle" else now > 0
            return MOMENT_BATTLE_TURN if played else None
        if battle:
            return MOMENT_BATTLE_END
        if after.mode == "overworld" and after.mode_state.detail == "free":
            for key, lid, same in self.explorer.talks_done:
                m = self.explorer.maps.get(key)
                p = m.people.get(lid) if m is not None else None
                if p is not None and p.category != "thing" and same <= 1:   # the same words again are no moment
                    return MOMENT_TALK
        return None

    def _moments(self, records: Sequence[Any], turns_before: int, maps_before: set[str]) -> tuple[Moment, ...]:
        """Every moment of this act by kind (``ActResult.moments``; the core's monologue levels decide which ask a
        comment), from its settled readings, the memories and RAM, in this order:

        - ``battle_start``: the act began outside battle and a reading in it was in one ("a battle with a wild
          PIDGEY began", "a battle with a trainer began");
        - ``battle_turn``, ``battle_end``: as ``_moment`` ("a battle turn played out", "the battle ended: you won");
        - ``faint``: a member of the party (by personality) had HP above 0 at the act's first reading and 0 at a
          later one, by its nickname ("CHARMANDER fainted");
        - ``catch``: a battle ended in the act with ``gBattleOutcome`` caught ("you caught PIDGEY");
        - ``new_person``: a conversation with a person (not a thing) ended whose ``Person.talks`` is 1, the first
          with them in this memory ("you talked with the fat man for the first time"); ``conversation`` for another
          that showed new words (``_moment``'s rule);
        - ``new_place``: a map read for the first time in this memory (``_arrivals``, saved with it; "you came to
          Viridian City for the first time");
        - ``item``: the bag's count of an item rose between the act's first and last readings, bought ones too
          ("POTION went into your bag", "2 POKé BALL went into your bag");
        - ``badge``: a badge flag set in the act ("you received the BOULDER BADGE");
        - ``new_member``: a personality in the party at the end that was not at the start ("PIDGEY joined your
          team").

        Nothing for an act that pressed nothing, nor around a battle the game plays by itself (the old man's, a
        Pokedude's). Reads the memories and RAM only; no frame passes."""
        if not records:
            return ()
        try:
            return tuple(self._find_moments(records, turns_before, maps_before))
        except Exception:  # noqa: BLE001 - a comment asked for is never a reason to lose the act
            return ()

    def _find_moments(self, records: Sequence[Any], turns_before: int, maps_before: set[str]) -> list[Moment]:
        first, last = records[0].before, records[-1].after
        frames = [first] + [r.after for r in records]
        battle = [f for r in records for f in (r.before, r.after) if f.mode == "battle"]
        if any(is_demonstration(f.mode_state) for f in battle):
            return []
        out: list[Moment] = []
        if battle and first.mode != "battle":
            seen = next((f.battle for f in battle if f.battle is not None and f.battle.opponents), None)
            if seen is not None and seen.is_trainer:
                out.append(Moment("battle_start", "a battle with a trainer began"))
            elif seen is not None and seen.opponents[0].species:
                out.append(Moment("battle_start", f"a battle with a wild {seen.opponents[0].species} began"))
            else:
                out.append(Moment("battle_start", "a battle began"))
        ended = bool(battle) and last.mode != "battle"
        if last.mode == "battle":
            now = self._battle_turns()
            if (now > turns_before) if first.mode == "battle" else now > 0:
                out.append(Moment("battle_turn", "a battle turn played out"))
        elif ended:
            outcome = last.snapshot.last_battle_outcome
            words = {"won": "the battle ended: you won", "lost": "the battle ended: you lost",
                     "ran": "the battle ended: you got away", "caught": "the battle ended with a catch"}
            out.append(Moment("battle_end", words.get(outcome, "the battle ended")))
        hp0 = {m.personality: m.hp for m in first.party if m.state == STATE_OK and m.species}
        fainted: list[str] = []
        for f in frames[1:]:
            for m in f.party:
                name = m.nickname or m.species      # as the game's "X fainted!" names it
                if m.state == STATE_OK and m.species and hp0.get(m.personality, 0) > 0 and m.hp == 0 \
                        and name not in fainted:
                    fainted.append(name)
        out += [Moment("faint", f"{name} fainted") for name in fainted]
        if ended and last.snapshot.last_battle_outcome == "caught":
            foe = next((f.battle.opponents[0].species for f in reversed(battle)
                        if f.battle is not None and f.battle.opponents and f.battle.opponents[0].species), None)
            out.append(Moment("catch", f"you caught {foe}" if foe else "you caught a wild Pokémon"))
        for key, lid, same in self.explorer.talks_done:
            m = self.explorer.maps.get(key)
            p = m.people.get(lid) if m is not None else None
            if p is None or p.category == "thing":
                continue
            who = p.name or p.speaker or f"the {p.word}"
            if p.talks == 1:
                out.append(Moment("new_person", f"you talked with {who} for the first time"))
            elif same <= 1:
                out.append(Moment("conversation", f"a conversation with {who} ended"))
        names: dict[str, str] = {}
        for f in frames:
            names.setdefault(f"{f.snapshot.map_group}.{f.snapshot.map_num}", place_label(f.location))
        here = f"{first.snapshot.map_group}.{first.snapshot.map_num}"   # where the act began is no place come to
        new_maps = [k for k in self._arrivals if k not in maps_before and k != here]
        out += [Moment("new_place", f"you came to {names.get(k, 'a new place')} for the first time") for k in new_maps]

        def counts(f) -> dict[int, tuple[str, int]]:
            got: dict[int, tuple[str, int]] = {}
            for pocket in f.snapshot.bag.values():
                for it in pocket:
                    if it.item_id and it.quantity > 0:
                        name, n = got.get(it.item_id, (it.name, 0))
                        got[it.item_id] = (name, n + it.quantity)
            return got
        was, now = counts(first), counts(last)
        for iid, (name, n) in now.items():
            more = n - was.get(iid, (name, 0))[1]
            if more > 0:
                out.append(Moment("item", f"{name} went into your bag" if more == 1 else f"{more} {name} went into your bag"))
        for i, (b0, b1) in enumerate(zip(first.snapshot.badges, last.snapshot.badges)):
            if b1 and not b0 and i < len(BADGES):
                out.append(Moment("badge", f"you received the {BADGES[i]}"))
        before = {m.personality for m in first.party if m.state == STATE_OK}
        if all(m.state in (STATE_OK, "empty") for m in first.party):
            for m in last.party:
                if m.state == STATE_OK and m.species and m.personality not in before:
                    out.append(Moment("new_member", f"{m.species} joined your team"))
        return out

    # --- moments worth a checkpoint (WP5.9) ------------------------------------------

    def _find_save_moments(self, records: Sequence[Any], start_data: dict[str, Any] | None,
                           maps_before: set[str], result: ActResult) -> None:
        """Keep the moments of this act (``savepoints.py``) for ``save_moments``, from its settled readings,
        the maps first read in it and, for a trainer battle that began in it, RAM. Never fails the act."""
        try:
            if start_data is None and records:
                start_data = records[0].before.data
            end = records[-1].after if records else (self._reading[0] if self._reading is not None else None)
            end_data = end.data if end is not None else None
            names: dict[str, str] = {}
            for r in records:
                for f in (r.before, r.after):
                    names.setdefault(f"{f.snapshot.map_group}.{f.snapshot.map_num}", f.location)
            new_maps = [names.get(k, k) for k in self._arrivals if k not in maps_before]
            wiped = not party_wiped(start_data) and (
                any(party_wiped(r.after.data) for r in records) or whited_out_text(result.seen_text))
            start_part = None
            if (start_data and end_data and start_data.get("map") == end_data.get("map")
                    and not start_data.get("intro") and self.explorer.parts is not None):
                key = f"{start_data['map'][0]}.{start_data['map'][1]}"
                start_part = self.explorer.parts.word(self.explorer.maps.get(key), key,
                                                      (start_data.get("x"), start_data.get("y")))
            found = self.save_points.act(start_data, end_data, new_maps=new_maps,
                                         boss=self._boss_battle(records, start_data, end),
                                         whited_out=wiped, start_part=start_part)
        except Exception:  # noqa: BLE001 - a save for later is never a reason to lose the act
            return
        self._save_moments = (self._save_moments + found)[-MAX_SAVE_MOMENTS:]

    def _boss_battle(self, records: Sequence[Any], start_data: dict[str, Any] | None, end) -> str | None:
        """The name of the boss (``savepoints.BOSS_CLASSES``) a trainer battle that began in this act is with,
        as the battle text names them ("LEADER BROCK"); None for any other act. Reads RAM only."""
        if (start_data or {}).get("mode") == "battle" or not any(r.after.mode == "battle" for r in records):
            return None
        sym = self.profile.symbol
        if not self.bridge.read32(sym("gBattleTypeFlags")) & BATTLE_TYPE_TRAINER:
            return None
        trainer = self.bridge.read16(sym("gTrainerBattleOpponent_A"))
        if not 0 < trainer < TRAINERS_COUNT:
            return None
        klass = self.bridge.read_range(sym("gTrainers") + trainer * TRAINER_SIZE, TRAINER_SIZE)[TRAINER_CLASS]
        if klass not in BOSS_CLASSES:
            return None
        rival = getattr(end.snapshot, "rival_name", None) if end is not None else None
        return trainer_name(self.bridge, self.profile, trainer, rival) or BOSS_CLASSES[klass]

    def save_moments(self) -> dict[str, Any]:
        """The moments found since the last call, and whether the game now is a free start (see
        ``Adapter.save_moments`` in ``interfaces.py``): in the field, nothing on screen, not a lag frame, and the
        emulator where the last settle left it. Reads RAM only (``read_facts``); no frame passes."""
        moments, self._save_moments = self._save_moments, []
        try:
            free = _free_start(read_facts(self.bridge, self.profile).data) and bool(self.executor.settled)
        except Exception:  # noqa: BLE001
            free = None
        return {"free": free, "moments": moments}

    def _visit_note(self, blocked_note: str | None) -> tuple[str | None, str | None]:
        """The visit note of this act (``Explorer.visit_note``), and the sentence of the blocked
        note it replaces: the way-back repeat count (WP7.12) when the departure note names the same
        door. The departure note is kept, since it says what came of the visit behind that door."""
        found = self.explorer.visit_note()
        if found is None:
            return None, None
        repeat = self.executor.repeat_note
        if found.door is not None and repeat is not None and tuple(repeat[1]) == found.door \
                and blocked_note and repeat[0] in blocked_note:
            return found.text, repeat[0]
        return found.text, None

    def _talk_feedback(self, feedback: str) -> str:
        """``feedback`` with "a dialog opened" naming who spoke, when the act began a conversation with a
        person the memory has a name for (``Explorer.speaker_of``: a trainer's name from its battle, or a
        speaker's label the game printed): "then a dialog opened with LEADER BROCK (young man) at (6,5)"
        (WP7.44). The first such conversation of the act, at the first "a dialog opened"; any other
        feedback comes back unchanged. When the act began no conversation but looked at a tile, the tile is
        named (WP7.82: "Dishes and plates are neatly lined up." had become a person MOM at (4,1) in Mistral's
        memory on Dec 13, 2026)."""
        words = DIALOG_OPENED if DIALOG_OPENED in feedback else DIALOG_OPENED.capitalize()
        if words not in feedback:
            return feedback
        for key, lid in self.explorer.talks_begun:
            who = self.explorer.speaker_of(key, lid)
            if who:
                p = self.explorer.maps[key].people[lid]
                return feedback.replace(words, f"{words} with {who} at ({p.x},{p.y})", 1)
        if self.explorer.looks_begun and not self.explorer.talks_begun:
            x, y = self.explorer.looks_begun[0][1]
            return feedback.replace(words, f"{words} from looking at the tile ({x},{y}), where no person stands", 1)
        return feedback

    def _same_text_note(self) -> str | None:
        """For the last conversation that ended in this act, when it showed the same text as at
        least ``SAME_TEXT_TIMES`` conversations with the same person or thing before it: the
        sentence that says so (see "The same text again" in the module docstring)."""
        for key, lid, same in reversed(self.explorer.talks_done):
            if same <= SAME_TEXT_TIMES:
                return None
            m = self.explorer.maps.get(key)
            p = m.people.get(lid) if m is not None else None
            if p is None:
                return None
            shown = "showed the same text" if p.category == "thing" else "said the same"
            who = p.who if p.name else f"The {p.word}"          # a trainer's name (WP7.44)
            return f"{who} at ({p.x},{p.y}) {shown} as the last {same - 1} times."
        return None

    def fingerprint(self) -> str:
        facts, _ = self.executor.facts()
        return frame_fingerprint(facts, self.bridge, self.profile)

    def milestones(self) -> list[str]:
        return list(self.tracker.reached)

    def watch_milestones(self, names: Sequence[str]) -> None:
        """Judge the trial conditions among ``names`` (``milestones.CONDITIONS``) from now on;
        the loop calls it with a scenario's pass, fail and recorded names after the start."""
        self.tracker.watch(names)
        self._note_owned()

    def _note_owned(self) -> None:
        """Give the tracker the species in the party and the PC boxes now, the start of ``caught_new`` (WP5.10),
        when that condition is watched; read once per start (about 0.1 ms), never on every reading."""
        if "caught_new" in self.tracker.watching:
            self.tracker.set_owned(owned_species(self.bridge, self.profile))

    def team_now(self) -> tuple[tuple[TeamMember, ...], tuple[TeamMember, ...]]:
        """The team and the opposing side as of now, for the watch window. Reads RAM only."""
        return self._team.update(read_facts(self.bridge, self.profile))

    @staticmethod
    def _hud_of(facts: Facts) -> Hud | None:
        """``team.hud_of``, or None should it fail: the place panel is for watchers and must never cost a turn."""
        try:
            return hud_of(facts)
        except Exception:  # noqa: BLE001
            return None

    def hud_now(self) -> Hud | None:
        """The web viewer's place panel as of now (WP8.32). Reads RAM only. The part of the place is the
        last reading's (the executor sets it on every reading) while the player is still on that map."""
        facts = read_facts(self.bridge, self.profile)
        last = self._reading[0] if self._reading is not None else None
        if last is not None and last.part and (last.snapshot.map_group, last.snapshot.map_num) == (
                facts.snapshot.map_group, facts.snapshot.map_num) and (last.snapshot.x, last.snapshot.y) == (
                facts.snapshot.x, facts.snapshot.y):
            object.__setattr__(facts, "part", last.part)
        return self._hud_of(facts)

    def icon(self, icon_key: str) -> bytes | None:
        """A party icon or a badge (``badge:N``) as RGBA PNG bytes, read from the ROM (cached); None when
        there is none."""
        return self._icons.get(icon_key)

    def prompt_text(self) -> str:
        return PROMPT_TEXT

    # --- run control ----------------------------------------------------------------

    def scenarios(self) -> dict[str, Scenario]:
        return scenario_table(self.profile.states_name, self.states_dir)

    def start(self, scenario: Scenario, idle_frames: int) -> None:
        if not isinstance(idle_frames, int) or idle_frames < 0:
            raise ValueError(f"idle_frames must be a non-negative int, got {idle_frames!r}")
        self.bridge.load_state(Path(scenario.state_path))
        self._refresh_parts()          # the objects standing are read again (WP7.55)
        self.explorer.reset()
        self._team.reset()
        self._battle_watch.reset()
        self.events.reset()
        self.status_clock.reset()
        self.learned.reset()
        self.clues.reset()
        self.wild_record.reset()
        self.remedies.reset()       # WP8.55
        self.progress.reset()       # WP8.60
        self.obstacles.reset()      # WP7.90
        self.transcript.reset()             # WP8.52
        self.move_ledger.reset()            # WP7.91
        self._learning = None
        self.save_points.reset()            # WP5.9
        self._save_moments = []
        self._observed = None
        self._decision_data = None
        self.last_events_text = None
        self._arrivals = {}
        self.last_story_mark = None
        self._owned_before = None
        self._novelty = set()
        self._reading = None
        self._in_battle = False
        self.executor.settled = False
        self.executor.last_settle = None
        self.executor.forget_text_boxes()
        self._target_at = None
        self.last_route_text = None
        self.last_visit_note = (None, None)
        facts = self._facts_without_stepping()
        if facts is not None:
            self.tracker.reset(facts.milestones_now)
        self.bridge.set_keys([])
        self.bridge.step(idle_frames)
        self.executor.settle()
        if facts is None:   # the state was saved on a lag frame: latch against the settled start
            settled, _ = self.executor.facts()
            self.tracker.reset(settled.milestones_now)
        self._note_owned()
        self.last_details = {}

    def _facts_without_stepping(self) -> Facts | None:
        facts = read_facts(self.bridge, self.profile)
        return None if facts.retry_advised else facts

    def save_checkpoint(self, path: Path) -> None:
        path = Path(path)
        self.bridge.save_state(path)
        last = self.executor.last_settle
        sidecar = {
            "version": SIDECAR_VERSION,
            "milestones_at_start": sorted(self.tracker.at_start),
            "milestones_reached": list(self.tracker.reached),
            "settled": bool(self.executor.settled and last is not None),
            "settle_how": last.how if last is not None else None,
            "exploration": self.explorer.to_json(),
            "battles": self._battle_watch.to_json(),
            "events": self.events.to_json(),
            "arrivals": dict(sorted(self._arrivals.items())),
            "status_ages": self.status_clock.to_json(),
            "learned": self.learned.to_json(),
            "clues": self.clues.to_json(),
            "battle_record": self.wild_record.to_json(),
            "remedies": self.remedies.to_json(),       # WP8.55
            "progress": self.progress.to_json(),       # WP8.60
            "obstacles": self.obstacles.to_json(),     # WP7.90
            "transcript": self.transcript.to_json(),            # WP8.52
            "save_points": self.save_points.to_json(),          # WP5.9
            "move_record": self.move_ledger.to_json(),          # WP7.91
        }
        _sidecar(path).write_text(json.dumps(sidecar, indent=1) + "\n", encoding="utf-8")

    def load_checkpoint(self, path: Path) -> None:
        path = Path(path)
        data = json.loads(_sidecar(path).read_text(encoding="utf-8"))
        if data.get("version") != SIDECAR_VERSION:
            raise ValueError(f"{_sidecar(path)}: unknown sidecar version {data.get('version')!r}")
        self.bridge.load_state(path)
        self._refresh_parts()          # the objects standing are read again (WP7.55)
        self.explorer.forget_position()
        self.explorer.merge_json(data.get("exploration"))   # absent in sidecars from before WP7.4
        self._battle_watch.load_json(data.get("battles"))     # absent in sidecars from before WP2.11
        self.events.load_json(data.get("events"))            # absent in sidecars from before WP7.27
        self.status_clock.load_json(data.get("status_ages"))  # absent in sidecars from before WP2.18
        self.learned.load_json(data.get("learned"))          # absent in sidecars from before WP8.33
        self.learned.take_events(self.events.events)         # where items were got, badges: from the log
        self.clues.load_json(data.get("clues"))              # absent in sidecars from before WP8.39
        self.wild_record.load_json(data.get("battle_record"))  # absent in sidecars from before WP8.45
        self.remedies.load_json(data.get("remedies"))          # absent in sidecars from before WP8.55
        self.progress.load_json(data.get("progress"))          # absent in sidecars from before WP8.60
        self.obstacles.load_json(data.get("obstacles"))        # absent in sidecars from before WP7.90
        self.save_points.load_json(data.get("save_points"))    # absent in sidecars from before WP5.9
        self._save_moments = []
        self._observe_data = None
        self._catch_battle = None
        self.transcript.load_json(data.get("transcript"))     # WP8.52: replaced (truncated), a new branch
        self.move_ledger.load_json(data.get("move_record"))   # WP7.91: replaced; absent before it (empty)
        self._observed = None
        self._decision_data = None
        arrivals = data.get("arrivals")                    # absent in sidecars from before WP8.18
        for key, act in (arrivals.items() if isinstance(arrivals, dict) else ()):
            if isinstance(act, int) and not isinstance(act, bool):
                self._arrivals[str(key)] = min(act, self._arrivals.get(str(key), act))
        for key in self.explorer.maps:
            self._arrivals.setdefault(key, 0)                # known before the record began
        self.last_story_mark = None
        self._team.reset()
        self._target_at = None
        self._novelty = set()
        self._reading = None
        self._in_battle = False
        self.tracker.reset(data["milestones_at_start"])
        for name in data["milestones_reached"]:   # one at a time keeps the recorded order
            self.tracker.update([name])
        self._note_owned()
        self.events.milestones |= set(self.tracker.all_true())   # reached before: never "first time" again
        self.executor.settled = False
        self.executor.last_settle = None
        self.executor.forget_text_boxes()
        if data["settled"]:
            self.executor.last_settle = Settle(data["settle_how"], 0, self.executor.mode())
            self.executor.settled = True
        self.last_details = {}

    def resume(self, path: Path, *, keep_memory: bool = True) -> list[str]:
        """Load a checkpoint as the start of a NEW trial (a run resumed from a save).

        As ``load_checkpoint``, except: every milestone reached by then (at the start of the
        trial that wrote it, or during it) is latched as at the start of this one, so
        ``milestones()`` is empty and none of them is reported again; the exploration memory
        and the species fought (``battles.py``) are the checkpoint's alone, or empty when
        ``keep_memory`` is false. No frame passes.
        Returns the milestones already reached, in story order (trial-only conditions left out: WP5.7)."""
        self.explorer.reset()
        self._battle_watch.fought = set()
        self.events.reset()
        self.learned.reset()
        self.clues.reset()
        self.wild_record.reset()
        self.remedies.reset()       # WP8.55
        self.progress.reset()       # WP8.60
        self.obstacles.reset()      # WP7.90
        self.save_points.reset()    # WP5.9
        self._arrivals = {}
        self._owned_before = None
        self.load_checkpoint(path)
        if not keep_memory:
            self.explorer.reset()
            self._battle_watch.fought = set()
            self.events.reset()
            self.status_clock.reset()          # the clock starts again: no age is known
            self.learned.reset()
            self.clues.reset()
            self.wild_record.reset()
            self.remedies.reset()       # WP8.55
            self.progress.reset()       # WP8.60
            self.obstacles.reset()      # WP7.90
            self.transcript.load_json(None)    # WP8.52: emptied, a new branch
            self.move_ledger.reset()           # WP7.91
            self.save_points.reset()           # WP5.9
            self._arrivals = {}
            self.events.milestones |= set(self.tracker.all_true())
        # a trial-only condition (``milestones.TRIAL_ONLY``: on_grass, entered_now:) belongs to the trial that saw
        # it: never handed over, so the loop does not take it for a milestone reached before (WP5.7)
        before = [n for n in self.tracker.all_true() if not is_trial_only(n)]
        self.tracker.reset(before)
        self._note_owned()
        return before

    def save_info(self) -> dict[str, Any]:
        """What a save listing shows of the game right now: location, party, badges, money
        and the milestones reached so far (in this trial or before it). Reads RAM only; no
        frame passes, so it can be called at any time without changing a trial."""
        facts = read_facts(self.bridge, self.profile)
        data = facts.data
        party = []
        for mon in data.get("party") or []:
            if not isinstance(mon, dict) or mon.get("state") != "ok":
                continue
            if mon.get("is_egg"):
                party.append("Egg")
                continue
            party.append(f"{mon.get('species')} Lv {mon.get('level')} {mon.get('hp')}/{mon.get('max_hp')}")
        last = self._reading[0] if self._reading is not None else None
        place = facts.location
        if last is not None and last.part and (last.snapshot.map_group, last.snapshot.map_num, last.snapshot.x,
                                               last.snapshot.y) == (facts.snapshot.map_group, facts.snapshot.map_num,
                                                                    facts.snapshot.x, facts.snapshot.y):
            place = last.place          # the part of the place, as the last reading named it (WP5.9)
        return {
            "location": facts.location,
            "place": place,
            "party": ", ".join(party) or None,
            "badges": data.get("badges"),
            "money": data.get("money"),
            "milestones": list(self.tracker.all_true()),
        }

    # --- looking around (WP8.36) ---------------------------------------------------------

    def _shared(self) -> dict[int, Any]:
        """The deep-copy memo of a look-around: what a copy of the adapter's attributes shares with the
        original instead of copying (the emulator behind the bridge, the profile's tables, the icon cache, the
        loop's text-box callback, and the adapter itself, so bound methods stay bound to it)."""
        shared: list[Any] = [self, self.bridge, self.profile, self._icons, self.executor.on_text_box]
        if self._cheats is not None:
            shared.append(self._cheats)
        return {id(x): x for x in shared if x is not None}

    def _memory_digest(self) -> str:
        """A digest of the adapter's memories as a checkpoint's sidecar keeps them, plus the battle count."""
        data = {
            "milestones_at_start": sorted(self.tracker.at_start),
            "milestones_reached": list(self.tracker.reached),
            "exploration": self.explorer.to_json(),
            "battles": self._battle_watch.to_json(),
            "events": self.events.to_json(),
            "arrivals": dict(sorted(self._arrivals.items())),
            "status_ages": self.status_clock.to_json(),
            "battle_record": self.wild_record.to_json(),
            "transcript": self.transcript.to_json(),
            "progress": self.progress.to_json(),
            "move_record": self.move_ledger.to_json(),
            "obstacles": self.obstacles.to_json(),
            "battle_count": self._battles,
        }
        return hashlib.sha1(json.dumps(data, sort_keys=True, default=str).encode("utf-8")).hexdigest()

    def _inspect_digests(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for name, regions in INSPECT_CHECKS:
            h = hashlib.sha1()
            for base, size in regions:
                h.update(self.bridge.read_range(base, size))
            out[name] = h.hexdigest()
        out["frame"] = hashlib.sha1(self.bridge.frame().convert("RGB").tobytes()).hexdigest()
        out["memory"] = self._memory_digest()
        return out

    def snapshot(self) -> InspectSnapshot:
        """Keep the game and this adapter as they are, and go on with a deep copy of the adapter's attributes
        (see the module docstring, WP8.36). No frame passes."""
        state = self.bridge.state_bytes()
        digests = self._inspect_digests()
        saved = self.__dict__
        self.__dict__ = copy.deepcopy(saved, self._shared())
        return InspectSnapshot(state, saved, digests)

    def restore(self, snapshot: InspectSnapshot) -> dict[str, Any]:
        """Put back what ``snapshot`` kept and check it (module docstring). Returns ``{"restored", "checks",
        "tries"}``; ``checks`` maps each check to ``{"before", "after", "same"}`` (digests cut to 16 characters)."""
        self.__dict__ = snapshot.saved
        after: dict[str, str] = {}
        tries = 0
        for tries in range(1, INSPECT_TRIES + 1):
            self.bridge.load_state_bytes(snapshot.state)
            after = self._inspect_digests()
            if after == snapshot.digests:
                break
        checks = {name: {"before": snapshot.digests[name][:16], "after": after.get(name, "")[:16],
                         "same": after.get(name) == snapshot.digests[name]} for name in snapshot.digests}
        return {"restored": all(c["same"] for c in checks.values()), "checks": checks, "tries": tries}

    def inspect_cards(self) -> list[dict[str, Any]]:
        """The info cards (``cards.py``) for the game as it is now, built on a throwaway copy of the adapter's
        attributes so that nothing the reading fills in stays (WP8.36). Reads only; no frame passes."""
        saved = self.__dict__
        self.__dict__ = copy.deepcopy(saved, self._shared())
        try:
            facts = read_facts(self.bridge, self.profile)
            explored = None
            if not facts.data.get("intro"):
                self._set_part(facts)
                s = facts.snapshot
                explored = self.explorer.text(f"{s.map_group}.{s.map_num}", s.x, s.y)
            return build_cards(self.bridge, self.profile, facts, explored)
        finally:
            self.__dict__ = saved

    def close(self) -> None:
        """Nothing to release: the bridge belongs to whoever built it. Kept for the runner."""
        self.last_details = {}

    def operator_command(self, text: str) -> str:
        """Run one operator command (``help`` lists them; see ``cheats.py``) and return plain lines
        saying what changed, before and after. Raises ValueError with a readable message for a line
        it cannot run, or when the game is not in a state where the write is safe. No frame passes."""
        if self._cheats is None:
            self._cheats = Cheats(self.bridge, self.profile)
        try:
            return self._cheats.run(text)
        finally:
            self._refresh_parts()      # a flag written without a frame (WP7.55)

    def describe(self) -> dict[str, Any]:
        return {
            "game_code": self.bridge.game_code(),
            "revision": self.bridge.rom_revision(),
            "rom_sha1": self.bridge.rom_sha1(),
            "core_version": self.bridge.core_version(),
            "profile": self.profile.name,
            "profile_core_version": self.profile.core_version,
        }


def _sidecar(path: Path) -> Path:
    return path.with_name(path.name + SIDECAR_SUFFIX)
