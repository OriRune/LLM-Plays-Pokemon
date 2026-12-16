"""Typed, validated configuration for a run.

One ``Config`` holds every setting the core modules use. It is loaded from a
TOML file (``load_config``) and written back out (``write_config``) as the
``config.toml`` copy stored in each run folder.

Strictness is the point: the experiment compares runs at different help
levels, so a misspelt switch must be an error, never a silently ignored key.
Unknown sections, unknown keys, wrong types and out-of-range values all raise
``ConfigError`` naming the offending ``section.key``.

Help switches and presets
-------------------------
``[help]`` names a ``preset`` (default ``baseline``) and may override single
switches on top of it. The resolved ``HelpConfig`` records the preset name and
the final value of every switch, and the written TOML does the same, so a
saved config says exactly what the model was shown.

The model's own last N action lists are *not* a switch. They are always sent,
sized by ``prompt.history_length`` (at least 1). ``action_feedback`` only
decides whether a feedback line accompanies each entry. That is how
``pixels_only`` keeps the model's memory of its own actions while giving it
no feedback from the harness.

Some switches are for features that do not exist yet. Turning one on is an
error at load time (see ``NOT_IMPLEMENTED_SWITCHES``). ``full`` is every
*implemented* switch on, so it gains a switch when that feature is built,
except the opt-in switches (``OPT_IN_SWITCHES``), which are built but in no
preset and must be turned on by name.

``knowledge_base`` (goals and named entries the model writes) replaces
``notes``: a config with both on is rejected. ``reflection`` (extra model
calls at pauses that update the knowledge base) and ``side_goals`` (a second,
separate list of things to look at on the way) need ``knowledge_base``.
All are opt-in for now. So is ``commentary``: an optional ``comment`` field in
the reply, the model's own remarks for people watching a run. It changes
nothing the model is told about the game and needs no other switch.

Two switches reach beyond the prompt text. ``auto_advance_text`` makes the
adapter page through plain text itself (the loop passes it to
``Adapter.act``), and ``tile_grid`` adds a text map of the screen to the
prompt. ``exploration_map`` adds what the model has seen of the current place
so far, with the exits seen and where those it used led. ``text_only`` is ``full`` without the screenshot, for runs that test a
model on a text description alone. A config where the model would get no
description of the game at all (no screenshot, no facts and no map) is
rejected at load time.

``pathfinder`` (opt-in, in no preset) lets a reply's actions hold
``{"walk_to": [x, y]}``: the adapter walks to that tile of the current place,
and ``{"go_to": "name"}``: the adapter walks toward a place it knows by that name.
Its switch is applied where the reply is parsed (the adapter only ever gets a
walk when it is on). The model needs coordinates to use it, so it needs
``ram_facts`` or ``tile_grid`` on.

``explore_target`` (opt-in, in no preset, needs ``exploration_map`` and ``pathfinder``) shows one line
naming where to explore next: a way out not used, else a side of the place not seen, else ground not
walked, else the exit toward a place with something left (``Observation.target_text``). It is its
own switch because naming one tile answers "where to go", which the explored text alone does not.
``goal_check`` (opt-in, in no preset, needs ``knowledge_base`` and ``ram_facts``) adds, under each goal
or side goal that names coordinates, one line saying what is at them in the place the player is in now
(the adapter's optional ``spot_of``). ``event_log`` (opt-in, in no preset, needs ``ram_facts``) shows a
short list of the moments the game's own state changed, each with the text the game showed then
(``Observation.events_text``). Neither says what to do.

``asked_line`` (opt-in, in no preset, needs ``ram_facts``) shows, right before the goals, the newest
thing the game asked or told the player to do, in the game's words, while what came with it still
holds (``Observation.asked_text``). ``goal_review`` (opt-in, needs ``reflection``) makes a reflection
answer for every goal whether it is kept, done or dropped, in place of rewriting the list freely.
``goal_ladder`` (opt-in, needs ``knowledge_base``, ``reflection``, ``ram_facts`` and ``loop_detection``;
not with ``goal_review``) puts closed questions, one at a time, about a goal held long without getting
anywhere, in place of the reflection an area notice or an escalation starts (``[prompt] ladder_*``);
each answer is checked against the record or has a consequence the harness carries out (see
``harness.core.loop``, "Goal ladder").
``goal_menu`` (opt-in, needs ``knowledge_base``, ``reflection``, ``ram_facts`` and ``loop_detection``; not
with ``goal_ladder``; WP8.28, the user's decision of Dec 4, 2026) asks, where the ladder would, one closed
question about the oldest goal held long without getting anywhere: keep it, take one of a few goals made
only from texts that turn's prompt showed (the exploration target line, the asked line, the untried list),
or write one's own (``[prompt] menu_*``; see ``harness.core.loop``, "Goal menu").
``recap`` (opt-in, in no preset, needs ``knowledge_base``; WP8.34) shows, after the goals, "What you did
earlier": short recaps of the last few stretches of play older than the turn history (``[prompt] recap_*``;
``harness.core.recap``). The harness's recaps are built and logged in every run; the switch only shows them.
``game_knowledge`` (opt-in, in no preset, needs ``ram_facts``; WP8.33) shows "What you have learned in this
game": a short section the adapter builds from what the player has seen happen (where ways out lead, what
people said, how each move fared against each foe by the game's own words, what items did and where they
were got, badges and where), ranked by the battle going on, the place and the words of the goals
(the adapter's optional ``game_knowledge``; ``prompt.game_knowledge_tokens`` long at most). Never game
knowledge from outside play; logged on every turn as ``extra["game_knowledge"]`` whatever the switch says.
``intent`` (opt-in, in no preset, needs ``knowledge_base``; WP8.37) lets a reply carry ``step``: one concrete
step for one goal, with what will show it is done, shown after the goals on every turn until the model says
it is done, blocked or dropped; a battle, a menu, text or a hint ending does not end it, and the next prompt
after one says "Back to your step" (``[prompt] step_turns``; ``harness.core.intent``).
``claim_check`` (opt-in, in no preset, needs ``knowledge_base`` and ``ram_facts``; WP8.38) puts under each
negative route claim the model's goals, side goals, matched entries and place notes hold ("Mt. Moon has no
Cerulean exit", "Route 4 east needs Cut") one line of what the game showed of the place it is about (the
adapter's ``claim_evidence``: exits not used, sides never seen, parts never stood in, stops in force, when the
player was last there). The claims are found and logged in every knowledge-base run; the switch only shows
them (``harness.core.claims``; ``[prompt] claim_expiry_turns``).
``person_check`` (opt-in, in no preset, needs ``knowledge_base`` and ``ram_facts``; WP7.74) puts under a goal,
side goal, matched entry or place note that names a person by a label the game printed ("LOSTELLE") one line
saying where and when the player last talked to them and what they said, when that was after the text was
written (the adapter's ``person_evidence``).
``local_ledger`` (opt-in, in no preset, needs ``exploration_map`` and ``pathfinder``, not with ``explore_action``; WP7.81)
puts what changed in the current place on this visit into the exploration target and the untried list
(``Observation.ledger``): after ground opened, a way out used before that has a walk now and had none earlier on the
visit; and no other place while that holds or something is left here. The texts are made and logged in every run
(``extra["ledger"]``); the switch only shows them, and the goal menu's candidates follow from what is shown.
``claim_test`` (opt-in, in no preset, needs ``claim_check``, ``pathfinder``, ``exploration_map`` and
``loop_detection``; WP8.43, strong help that acts, so only in a stall window) turns one negative route claim
into a closed choice: on a turn whose prompt shows a stuck notice, when a goal, side goal, memory entry or
place note says a way is blocked and the exploration memory holds, in a place the claim names, something not
yet examined (a side never on screen, an exit never used) that ways the player has gone through reach, the
Notice section ends with one question quoting the claim, what the game has not shown, and the offer of the
reply item ``{"test": 1}``, which walks the player there through used exits (the adapter's
``claim_test_offer`` and ``act(..., claim_test=)``). At most one offer per window, the same claim not again
for ``[prompt] claim_test_cooldown`` turns; the offer stays open ``[prompt] claim_test_turns`` turns. After
the walk the claim's line carries "Tested on turn N: ..." for the cooldown's turns; the harness never edits
the claim. Logged as ``extra["claim_test"]``.
``clues`` (opt-in, in no preset, needs ``dialog_text`` and ``action_feedback``; WP8.39) adds, after the result
of an act that met something blocking the way with text saying so (a tree that "can be CUT", a guard, a
locked door), one line quoting up to two earlier texts the player saw that share a rare word in capitals
with it, with place and how long ago (``ActResult.clue_note``; ``harness.core.clues``). Only texts the game
showed this player; the matcher runs and is logged as ``extra["clues"]`` whatever the switch says.
``battle_record`` (needs ``ram_facts`` and ``knowledge_base``; WP8.45; on by default since Dec 7, 2026, the
user's decision: it left ``OPT_IN_SWITCHES``; it is in no preset, and a config that does not name it gets it on
exactly when ``ram_facts`` and ``knowledge_base`` are on, whatever the preset, and off otherwise with no error;
``false`` keeps it off, and only an explicit ``true`` without its needs is an error; the resolved value is in
every written ``config.toml``) puts into the facts of
a wild battle, while a pinned goal, goal or side goal is about catching (the adapter reads that from the goal
texts), the tally of the player's own last wild battles fought while trying to catch (caught, the foe fainted
from the player's move, it fled or teleported away, the player ran) and the player's last catch (the foe, when,
where, the ball), right after the opponent and active lines (the adapter's optional ``battle_record``). True
state of the player's own past only; asked and logged as ``extra["battle_record"]`` on every turn it has lines,
whatever the switch says.
``goal_tie`` (opt-in, in no preset, needs ``exploration_map``, ``knowledge_base`` and ``ram_facts``; WP8.46)
adds one line, right after the exploration target line (or where it would be), tying the first goal (the first
pinned goal, else the model's goal 1) to something the player can reach (the adapter's optional ``goal_tie``):
a place the exploration memory holds and the exits to it by ways used ('For your goal 1: go_to "Pewter City"
reaches it, 2 exits by ways you have used.'), a person, sign, door or item ball at a coordinate the goal names
and the planner's steps to it, for a catch goal the nearest tall grass once a text the player saw tied wild
Pokémon to grass, for a healing goal the nearest Pokémon Center the player has been in. Only while the player is
free in the field; asked and logged as ``extra["goal_tie"]`` on every turn it has a line, whatever the switch
says. The WP6.11 replay probe: the first action went toward goal 1 on 69% of replies against 57%.
``journey`` (opt-in, in no preset, needs ``pathfinder`` and ``exploration_map``; WP8.47; memory, not strong help:
it acts for nothing) keeps a ``go_to`` trip that crossed an exit and has not arrived (``harness.core.journey``):
while it is open, on every turn the player is free to walk (after a battle, text or another action as well),
the prompt shows right before the goals "You are on the way to X (go_to sent on turn N, K exits left; next
through Y). Send {"go_to": "X"} to go on, or send something else to change plan."; and while an exit toward it
was crossed within ``[stuck] journey_quiet_turns`` model turns the area notice and the escalation are held
(the level 1 nudge still fires; held in every run since WP7.89, whatever the switch says). It ends on arrival,
a failed go_to, a go_to elsewhere, or ``[prompt] journey_turns`` model turns with no crossing toward it. Computed
and logged as ``extra["journey"]`` in every run; the switch decides what is shown (and, until WP7.89, whether the
stuck detector was told).
``catch_facts``, ``said_vs_pressed``, ``remedy_record`` (WP8.53 to WP8.55; opt-in, in no preset; memory, not
strong help: each shows only what this player saw, did or was told, at the decision it bears on, and is computed
and logged whatever the switch says). ``catch_facts`` (needs ``ram_facts`` and ``knowledge_base``): in a wild
battle while a goal is about catching, at its first prompt and at the action menu, the party's size ("Party: 6 of
6."), what the game said of where the last catch went ("transferred to BILL'S PC"), the foe's species against the
party and the catches the battle record saw, and the species a goal names (the adapter's optional
``catch_facts``; ``extra["catch_facts"]``). ``said_vs_pressed`` (needs ``action_feedback``): after a turn whose
reasoning named one entry of a menu as its choice and whose presses chose another, the next prompt at the same
kind of menu adds to the result "Last turn you said WATER GUN; the press chose TACKLE." (the adapter's optional
``menu_picks`` and ``menu_now``; the matching of the reasoning is ``harness.core.said_pressed``;
``extra["said_vs_pressed"]``). ``remedy_record`` (needs ``ram_facts``): at a heal decision (a goal about healing
newly written, the first attempt that did nothing in a stretch of need, or a party member with a status condition
under half HP), the facts end with the last healing the player saw work (an item and what it did, a person or
place that healed the party; never a white-out) and the last attempt that did nothing (the adapter's optional
``remedy_record``; ``extra["remedy_record"]``).
``progress_record`` (opt-in, in no preset, needs ``ram_facts``; WP8.60; memory, not strong help) adds up to two short
sections after the goals, in a turn's prompt and a reflection's: "What you did here before" (ground of this map the player
opened before by pushing a boulder, blocked again now: the shortest whole run of pushes it made, as history) and
"Standing now because of what you did" (what it opened that is still open in this place, and where it had gone when
earlier ones were found undone). From the adapter's optional ``progress_record``; logged as ``extra["progress_record"]``
in every run.
``obstacle_record`` (opt-in, in no preset, needs ``ram_facts``; WP7.90, P4; memory, not strong help) adds a section
"Tried before here" right after the result of the last action, while the player is free to walk on the map of an
obstacle tried at least three times (a walk_to or go_to that found no way, or a step whose message ended with the game
putting the player back): after an act that tried it again, on arriving on its map, and on coming to a tile it was tried
from. It counts the tries and says whether anything the game keeps changed since the last one (the boulders here, the
ground here, the party's moves, the key items and TMs, the story's flags and vars), naming what did. From the adapter's
optional ``obstacle_record``; logged as ``extra["obstacle_record"]`` in every run. ``obstacle_contrast`` (opt-in, needs
``obstacle_record``; its own measured arm) adds to that section, once per visit, the openings of the same region the
player itself made by pushing a boulder ("What has changed such an answer before, in your own record: ...").
``matchup_record`` (opt-in, in no preset, needs ``ram_facts`` and ``dialog_text``; WP8.52, stage 1 of the battle
evidence feed; memory, not strong help) adds one line to the facts at the battle's action menu and move list, in a
single battle the player fights: for each move the active Pokémon may choose now, in menu order, the explicit
effect messages ("It's super effective!", "It's not very effective…", "It doesn't affect X…") the model was shown
after that species' earlier uses of the move on the foe species now on the field, with the use counts
(``harness.gen3.transcript``; the adapter's optional ``matchup_line``). Not shown when no move the Pokémon may
choose has such a message, at any other screen (the change question included), in doubles or demonstrations,
or when the foe on the field is in doubt. Asked and logged as ``extra["matchups"]`` at every decision reading,
whatever the switch says; with the switch off every prompt is byte-identical.
``menu_choice`` (needs ``dialog_text``; on in ``full`` and ``text_only`` since Dec 1, 2026, the user's
decision after the 12B won 10 of 10 of two battle tests with it and 2 and 5 of 10 without) lets a reply
pick an entry of the menu on screen by its name (``{"choose": "FIGHT"}``), the adapter moving the cursor
and pressing A, and shows such a menu as a list of its entries. A preset that brings it leaves it off
when ``dialog_text`` is turned off; asked for by name without ``dialog_text`` it is an error.

``visit_record`` (opt-in, in no preset, needs ``exploration_map``) shows what the adapter's memory
holds of the player's comings and goings: after an act that changed the place, how often the place
entered or left was visited and what the last visit there held (``ActResult.visit_note``, added to the
feedback), and a line of the last places in order while they change often (``Observation.route_text``).
``explore_action`` (opt-in, in no preset, needs ``pathfinder``, ``exploration_map`` and
``loop_detection``; WP7.33, the user's decision of Dec 1, 2026: strong help, tried only restricted) is
help that acts: a reply item ``{"explore": true}`` makes the adapter walk, by itself, to what its
exploration memory names as the next thing to explore. It is offered only in a window: on a turn whose
prompt shows a stuck notice (a nudge, an area notice or an escalation) and on the next
``prompt.explore_turns`` turns; one explore that walked closes the window until the next notice. Only
in the window does the prompt mention it (one sentence in the Notice section); sent outside it, the
item presses nothing and the feedback says it is offered only after a notice. The loop tells
``Adapter.act`` whether it is offered (``explore=``) and logs the window in ``extra["explore"]``.

``naming`` (opt-in, in no preset, needs ``dialog_text``; WP7.40, the user's request of Dec 3, 2026: the model
names things itself) is help that acts: a reply item ``{"type": "NAME"}`` makes the adapter type NAME on
the game's naming screen and confirm it, driving the keyboard itself, and the rules say in one sentence
that a name the game asks for is the model's to choose. The naming screen and what was typed are read in
the text on screen, which a type needs; asked for without ``dialog_text`` it is an error.

``turn_action`` (opt-in, in no preset; WP7.82) is help that acts: a reply item ``{"turn": "DOWN"}`` makes the adapter
turn the player to face that way without a step, which the normal press cannot do on open ground: something hidden on
grass whose only open neighbour faces it along the way could never be picked up (Terra, Dec 13, 2026, some 250 turns).
The rules say it in one sentence; where the player cannot turn in place (on a bicycle) the feedback says so.

``move_record`` (opt-in, in no preset, needs ``ram_facts`` and ``dialog_text``; WP7.91, the user's decision of Dec
14, 2026) adds the player's own record with the Pokémon's moves to the facts on the screens where a move is learned
or forgotten: uses and foes that fainted right after each, when its PP last came back to full, how it was learned
and whether a TM left the bag (``prompt.move_record_scope`` ``game`` or ``recent``). Memory, not game knowledge.

``tips`` (opt-in, in no preset; WP5.5, the user's decision of Dec 3, 2026: game knowledge is allowed only as
its own measured help level, never in the defaults) shows the sentences of ``prompt.tips``, as written, in a
section of every prompt and reflection ("Tips from the person running this game"). They belong to the
config (recorded in the run's ``config.toml``), not to the operator: a trial with tips is not assisted and
the tips are not cut after ``prompt.hint_turns``. The switch on with no tips, or tips with the switch off,
is an error. Since WP8.29 a tip may also be a table ``{ text = "...", places = ["Mt. Moon", "Route 4"] }``,
shown only on turns whose location is one of those places (``harness.core.tips.place_matches``), and
``prompt.tips_voice`` names the section's title. Tips the operator gives or changes during a run (operator
kinds ``tip``, ``tip_edit``, ``tip_on``, ``tip_off``, ``tip_remove``) are shown whatever this switch says
and make the trial assisted.

``character`` (opt-in, in no preset, needs ``commentary`` and ``knowledge_base``; WP8.21, the user's wish of
Dec 3, 2026 that a run be entertaining to watch) gives the model a character sheet it writes itself before its
first turn (traits as leanings, tastes, a few lines of backstory, how it speaks; ``[character]``), shows it
every turn as "Your character", asks for a ``comment`` in that voice at the moments worth one (since WP8.22
optional, with an invitation after ``[character] quiet_turns`` quiet turns; since WP8.23 a rule naming the
moments, and a comment within ``[character] min_gap`` turns of the last one shown, outside a moment, is held
back), shows the model its own comments
(``comments_in_history``, and "What you said here before") and lets a reflection rewrite the sheet. A run with a character plays differently: it is its own condition and stays out of
measured comparisons. ``[character]`` with a ``voice`` or ``presets`` and the switch off is an error.

``walk_around`` (opt-in, in no preset, needs ``pathfinder``) is help that acts: when the model's
actions begin with a run of direction presses that is blocked before its last press, the adapter
walks the player around what is in the way to the tile the run would have ended on, when that
tile can be stood on and the way is short (``[walk]``: at most ``around_steps_per_press`` steps per
press of the run plus ``around_extra_steps``). The loop passes it to ``Adapter.act`` as a
``WalkAround``; with the switch off ``act`` is called exactly as before.

``place_notes`` (opt-in, in no preset) lets the model keep a short list of
notes per place (``place_note`` in a reply), shown while it is there. It needs
``knowledge_base`` (the notes are kept there) and ``ram_facts``: the place
comes from ``Observation.location``, which is read from RAM, so without the
facts the notes would tell the model where it is.

``thinking_on_demand`` (opt-in, in no preset) is help that acts on the model's behalf, like
``auto_advance_text``: it changes how the model is called, not what the prompt says. Ordinary play
calls are made with thinking off, and thinking (at ``model.thinking``, which must not be ``"off"``)
is asked for only on a play turn whose prompt shows a stuck notice (a nudge, an area notice or an
escalation, with ``loop_detection`` on), on the play turn after one skipped for an invalid reply
(not after a server failure), and on the reflections ``model.thinking_reflections`` names. Story
calls never think under it. Each trigger is something the model is being shown on that turn, so
whether it thinks discloses nothing a switch hides. The loop applies the switch where it calls the
model (``model.thinking_max_tokens``, the thinking cap, applies with or without it).
"""
from __future__ import annotations

import difflib
import ipaddress
import math
import os
import re
import tomllib
from dataclasses import dataclass, field, fields, replace
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlsplit

from harness.core.tips import DEFAULT_VOICE, Tip, tip_places, tip_text

KNOWLEDGE_FULL = ("refuse", "archive")
"""``prompt.knowledge_full``: what a full memory does with a new entry."""

__all__ = [
    "CharacterConfig",
    "Config",
    "ConfigError",
    "HelpConfig",
    "ModelConfig",
    "PromptConfig",
    "RunConfig",
    "StuckConfig",
    "HELP_SWITCHES",
    "NOT_IMPLEMENTED_SWITCHES",
    "OPT_IN_SWITCHES",
    "NEEDS_DEFAULT_SWITCHES",
    "PRESETS",
    "THINKING_LEVELS",
    "THINKING_REFLECTIONS",
    "THINKING_STYLES",
    "apply_overrides",
    "comments_in_history",
    "is_private_host",
    "load_config",
    "parse_config",
    "to_toml",
    "write_config",
]


class ConfigError(ValueError):
    """A config file or object is invalid. The message names the key."""


# --------------------------------------------------------------------------
# Help switches and presets
# --------------------------------------------------------------------------

#: Every help switch, in the order of the spec's table.
HELP_SWITCHES: tuple[str, ...] = (
    "screenshot",
    "ram_facts",
    "dialog_text",
    "action_feedback",
    "loop_detection",
    "notes",
    "auto_advance_text",
    "knowledge_base",
    "reflection",
    "commentary",
    "side_goals",
    "turn_summary",
    "notes_review",
    "grid_overlay",
    "tile_grid",
    "exploration_map",
    "pathfinder",
    "place_notes",
    "walk_around",
    "thinking_on_demand",
    "explore_target",
    "visit_record",
    "goal_check",
    "event_log",
    "asked_line",
    "goal_review",
    "menu_choice",
    "goal_ladder",
    "explore_action",
    "tips",
    "character",
    "naming",
    "goal_menu",
    "recap",
    "game_knowledge",
    "intent",
    "claim_check",
    "clues",
    "claim_test",
    "battle_record",
    "goal_tie",
    "journey",
    # WP8.53 to WP8.55
    "catch_facts",
    "said_vs_pressed",
    "remedy_record",
    "matchup_record",   # WP8.52
    "person_check",     # WP7.74
    "progress_record",  # WP8.60
    "local_ledger",     # WP7.81
    "turn_action",      # WP7.82
    "move_record",      # WP7.91
    "obstacle_record",    # WP7.90
    "obstacle_contrast",  # WP7.90
)

# ---- NOT YET IMPLEMENTED ---------------------------------------------------
# Switches whose feature is not built. Turning one on is a load-time error.
# The orchestrator removes a name from this set when its feature lands.
NOT_IMPLEMENTED_SWITCHES: frozenset[str] = frozenset(
    {
        "turn_summary",
        "notes_review",
        "grid_overlay",
    }
)
# -----------------------------------------------------------------------------

#: Switches that are built but in no preset; a config turns them on by name.
#: ``full`` leaves them off (``knowledge_base`` would clash with ``notes``).
OPT_IN_SWITCHES: frozenset[str] = frozenset(
    {"knowledge_base", "reflection", "commentary", "side_goals", "pathfinder", "place_notes", "walk_around",
     "thinking_on_demand", "explore_target", "visit_record", "goal_check", "event_log",
     "asked_line", "goal_review", "goal_ladder", "explore_action", "tips", "character", "naming", "goal_menu",
     "recap", "game_knowledge", "intent", "claim_check", "clues", "claim_test",
     "goal_tie", "journey",
     "catch_facts", "said_vs_pressed", "remedy_record",   # WP8.53 to WP8.55
     "matchup_record",                                     # WP8.52
     "person_check",                                       # WP7.74
     "progress_record",                                    # WP8.60
     "local_ledger",                                       # WP7.81
     "turn_action",                                        # WP7.82
     "move_record",                                        # WP7.91
     "obstacle_record", "obstacle_contrast"}               # WP7.90
)

_BASELINE_ON = frozenset(
    {
        "screenshot",
        "ram_facts",
        "dialog_text",
        "action_feedback",
        "loop_detection",
        "notes",
        "auto_advance_text",
    }
)
#: Switches that are not opt-in but in no preset: a config that does not name one gets it on exactly when its needs
#: are on (``HelpConfig.__post_init__``), so a preset never changes with them. Only ``battle_record`` (WP8.51).
NEEDS_DEFAULT_SWITCHES: frozenset[str] = frozenset({"battle_record"})

_FULL_ON = frozenset(n for n in HELP_SWITCHES if n not in NOT_IMPLEMENTED_SWITCHES and n not in OPT_IN_SWITCHES
                     and n not in NEEDS_DEFAULT_SWITCHES)

#: Switch values per preset. ``pixels_only`` is the screenshot alone (history
#: is not a switch, see the module docstring). ``baseline`` is the version 1
#: defaults plus ``auto_advance_text``. ``full`` is every implemented switch on
#: that is not opt-in (today ``baseline`` plus ``tile_grid``, ``exploration_map`` and ``menu_choice``).
#: ``text_only`` is ``full`` without the screenshot: facts, dialog, map and the rest, no picture.
PRESETS: dict[str, dict[str, bool]] = {
    "pixels_only": {name: name == "screenshot" for name in HELP_SWITCHES},
    "baseline": {name: name in _BASELINE_ON for name in HELP_SWITCHES},
    "full": {name: name in _FULL_ON for name in HELP_SWITCHES},
    "text_only": {name: name in _FULL_ON and name != "screenshot" for name in HELP_SWITCHES},
}

THINKING_LEVELS: tuple[str, ...] = ("off", "low", "medium", "high")

#: How the model client asks a runtime for a thinking level (``model.thinking_style``).
#: ``reasoning_effort``: the top-level ``reasoning_effort`` field (off is sent as
#: ``"none"``); Strata, Ollama and recent llama.cpp read it.
#: ``chat_template_kwargs``: ``chat_template_kwargs.enable_thinking``, for runtimes that
#: only know the template switch (low, medium and high then all mean "on").
#: ``none``: nothing is sent, so the runtime's own default applies; only
#: ``thinking = "off"`` is accepted with it, and it then means "not asked".
THINKING_STYLES: tuple[str, ...] = ("reasoning_effort", "chat_template_kwargs", "none")

#: Which reflections think under ``thinking_on_demand`` (``model.thinking_reflections``): ``all``,
#: only those started by an escalation or a milestone (``escalation_milestone``), or ``none``.
THINKING_REFLECTIONS: tuple[str, ...] = ("all", "escalation_milestone", "none")

# --- WP3.11: the codex_cli backend (begin) ---
#: How model calls are made (``model.backend``): ``http`` (an OpenAI-compatible server at ``base_url``) or
#: ``codex_cli`` (the Codex CLI under the user's subscription, ``harness/core/codex_client.py``).
BACKENDS: tuple[str, ...] = ("http", "codex_cli")
#: The reasoning efforts ``model.reasoning_effort`` may name for ``codex_cli`` (the subscription models'
#: levels in the CLI's model list of Dec 7, 2026, without ``ultra``, which delegates to sub-agents).
CODEX_EFFORTS: tuple[str, ...] = ("low", "medium", "high", "xhigh", "max")
# --- WP3.11 (end) ---

_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
_CGNAT = ipaddress.ip_network("100.64.0.0/10")  # shared address space, used by Tailscale


# --------------------------------------------------------------------------
# Value checks. Each takes the "section.key" label so errors name the key.
# --------------------------------------------------------------------------


def _bool(label: str, v: Any) -> bool:
    if not isinstance(v, bool):
        raise ConfigError(f"{label}: expected true or false, got {v!r}")
    return v


def _int(label: str, v: Any, lo: int | None = None, hi: int | None = None) -> int:
    if isinstance(v, bool) or not isinstance(v, int):
        raise ConfigError(f"{label}: expected an integer, got {v!r}")
    if lo is not None and v < lo:
        raise ConfigError(f"{label}: must be at least {lo}, got {v}")
    if hi is not None and v > hi:
        raise ConfigError(f"{label}: must be at most {hi}, got {v}")
    return v


def _float(label: str, v: Any, lo: float | None = None, lo_open: bool = False) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ConfigError(f"{label}: expected a number, got {v!r}")
    v = float(v)
    if not math.isfinite(v):
        raise ConfigError(f"{label}: must be finite, got {v}")
    if lo is not None and (v <= lo if lo_open else v < lo):
        word = "greater than" if lo_open else "at least"
        raise ConfigError(f"{label}: must be {word} {lo}, got {v}")
    return v


def _str(label: str, v: Any) -> str:
    if not isinstance(v, str):
        raise ConfigError(f"{label}: expected a string, got {v!r}")
    if not v.strip():
        raise ConfigError(f"{label}: must not be empty")
    return v


def _tips(label: str, v: Any) -> tuple[str, ...]:
    """A list of tips: each a string that is not empty and holds no line break (one tip, one line)."""
    if not isinstance(v, (list, tuple)):
        raise ConfigError(f"{label}: expected a list of strings, got {v!r}")
    out = []
    for i, tip in enumerate(v):
        tip = _str(f"{label}[{i}]", tip).strip()
        if "\n" in tip or "\r" in tip:
            raise ConfigError(f"{label}[{i}]: one tip is one line; split it into several tips")
        out.append(tip)
    return tuple(out)


def _config_tips(label: str, v: Any) -> tuple[str | Tip, ...]:
    """``prompt.tips``: each a one-line string (shown everywhere), or a table ``{ text = "...", places =
    [...] }`` shown only in those places (WP8.29). A table without places is the plain string."""
    if not isinstance(v, (list, tuple)):
        raise ConfigError(f"{label}: expected a list of strings or tables, got {v!r}")
    out: list[str | Tip] = []
    for i, tip in enumerate(v):
        item = f"{label}[{i}]"
        try:
            if isinstance(tip, Tip):
                if tip.source != "config" or tip.turns is not None or tip.added is not None:
                    raise ConfigError(f"{item}: a config tip has only text and places")
                tip = {"text": tip.text, "places": list(tip.places)} if tip.places else tip.text
            if isinstance(tip, Mapping):
                unknown = sorted(set(tip) - {"text", "places"})
                if unknown:
                    raise ConfigError(f"{item}: unknown key {unknown[0]!r} in a tip table; a config tip has text and "
                                      "places (turns is for the operator's tips only)")
                if "text" not in tip:
                    raise ConfigError(f'{item}: a tip table needs text = "..."')
                text = tip_text(f"{item}.text", tip["text"])
                places = tip_places(f"{item}.places", tip["places"]) if "places" in tip else ()
                out.append(Tip(text, places) if places else text)
            elif isinstance(tip, str):
                out.append(tip_text(item, tip))
            else:
                raise ConfigError(f'{item}: expected a string or a table {{ text = "...", places = [...] }}, got {tip!r}')
        except ValueError as exc:
            raise ConfigError(str(exc)) from None
    return tuple(out)


def _path(label: str, v: Any) -> Path:
    if isinstance(v, Path):
        v = str(v)
    return Path(_str(label, v))


def is_private_host(host: str) -> bool:
    """True for ``localhost`` and for loopback, private-network, link-local and
    shared (100.64.0.0/10) IP literals. A host name other than ``localhost`` is
    not resolved and counts as not private: use its address, or set
    ``model.allow_remote_url``."""
    host = host.strip("[]").split("%", 1)[0].lower().rstrip(".")
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_loopback or ip.is_private or ip.is_link_local or (ip.version == 4 and ip in _CGNAT)


def _set(obj: Any, name: str, value: Any) -> None:
    object.__setattr__(obj, name, value)  # the dataclasses are frozen


# --------------------------------------------------------------------------
# Sections
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class ModelConfig:
    """One config block per model: changing models means changing this."""

    base_url: str = "http://127.0.0.1:8080/v1"
    """OpenAI-compatible endpoint, including the ``/v1`` part. Placeholder."""
    name: str = "qwen3.8-flash-next"
    """Model name sent to the server. Placeholder."""
    temperature: float = 0.2
    """Small but not zero, so the seed has an effect."""
    max_tokens: int = 300
    """Output token cap per reply."""
    thinking: str = "off"
    """One of ``THINKING_LEVELS``."""
    request_timeout_s: float = 120.0
    """Seconds the server may stay silent (connecting or waiting for the reply)."""
    json_schema: bool = False
    """Send the reply JSON schema with each request. Only turn on for a
    runtime that supports schema-constrained output. Strata only prompts for
    the schema and validates the reply, answering HTTP 502 (and so losing the
    text) when it does not match: leave this off for Strata."""
    thinking_style: str = "reasoning_effort"
    """How ``thinking`` is sent, one of ``THINKING_STYLES``."""
    api_key_env: str = ""
    """Name of the environment variable that holds the server's API key, or
    empty for a server without one. The key itself never goes in the config."""
    allow_remote_url: bool = False
    """Allow a ``base_url`` that is not loopback or on a private network.
    The harness sends screenshots to this URL; leave off unless you mean it."""
    connection_retries: int = 2
    """Extra attempts after a connection-level failure (refused, reset, not
    reachable). A reply that arrived, or a timeout, is never retried."""
    outage_wait_s: float = 0.0
    """How long a turn's model call keeps being tried again, with the same seed, after
    the server failed (not reachable, a timeout, a server error, a broken reply), before
    the turn is given up as before. 0 keeps the old behaviour: the turn is skipped at the
    first failure, and five such turns in a row end the trial. For an unattended run,
    1800 rides out a server that restarts. A request the server refuses (HTTP 4xx) is
    never waited on."""
    stream: bool = False
    """Ask the server for a server-sent-events stream and read the reply as it
    is written. The result is the same as without it; a watcher can see the
    reply grow (``--watch`` turns this on). With streaming, ``request_timeout_s``
    is how long the server may stay silent between two pieces."""
    thinking_max_tokens: int = 0
    """The most thinking one call may do before the harness stops it; 0 is no cap. It applies to
    calls that ask for thinking (``thinking`` not ``"off"``, or a call ``help.thinking_on_demand``
    makes think), on any server. Such a call is streamed (by the client itself when ``stream`` is
    off, and then nobody watching sees its pieces) and closed once the thinking received passes the
    cap before any reply text has started; the loop then asks again with thinking off. A runtime
    such as llama.cpp counts thinking inside ``max_tokens``, so a thinking call with a cap is sent
    ``max_tokens`` (the reply's own cap) plus this, while a call without thinking is sent
    ``max_tokens`` alone."""
    thinking_loop_cut: bool = True
    """A call with a thinking cap is also stopped, and asked again with thinking off, once its
    thinking repeats itself (``model_client.thinking_loops``), without waiting for the cap. Gemma 4
    12B's reflections went round one list of checks until any cap, 2,000 or 6,000 tokens."""
    thinking_reflections: str = "all"
    """Under ``help.thinking_on_demand``, which reflections think: ``all``, ``escalation_milestone``
    (only those started by an escalation or a milestone) or ``none``. Unused without the switch,
    when every call asks for ``thinking``."""
    provider: tuple[str, ...] = ()
    """OpenRouter only: the providers that may serve the model, in order, with no fallback to others
    (sent as ``"provider": {"order": [...], "allow_fallbacks": false}``). Empty sends nothing and lets
    OpenRouter route each call, which can mix quantizations within one trial (the user's decision of
    Dec 5, 2026: a hosted test pins one provider)."""
    # --- WP3.11: the codex_cli backend (begin) ---
    backend: str = "http"
    """How calls reach the model, one of ``BACKENDS``: ``http`` posts to ``base_url`` (``ModelClient``);
    ``codex_cli`` runs the user's own Codex CLI, ``codex exec``, once per call under the user's ChatGPT
    subscription (``harness/core/codex_client.py``; the user's decision of Dec 7, 2026, an exception to
    AGENTS.md rule 9). With ``codex_cli`` the prompt and screenshot go to OpenAI, so
    ``allow_remote_url`` must be true; ``base_url``, ``thinking_style`` and ``max_tokens`` are not used
    (the CLI has no token cap), ``api_key_env`` and ``provider`` must be empty, ``thinking_max_tokens``
    must be 0, ``json_schema`` passes the reply schema as ``--output-schema``, ``request_timeout_s`` is the
    whole call's limit, and the seed is not supported (recorded, not sent)."""
    codex_path: str = "codex"
    """``codex_cli`` only: the Codex CLI to run, a command name looked up on ``PATH`` (then
    ``~/.local/bin``) or a path."""
    reasoning_effort: str = ""
    """``codex_cli`` only: the reasoning effort every call asks for, one of ``CODEX_EFFORTS``. Empty takes it
    from the call's thinking level: ``off`` and ``low`` ask ``low`` (the least the subscription models
    accept), ``medium`` and ``high`` themselves, so ``help.thinking_on_demand`` still works; set, it holds
    for every call and thinking on demand changes nothing."""
    # --- WP3.11 (end) ---

    def __post_init__(self) -> None:
        _set(self, "base_url", _str("model.base_url", self.base_url))
        if not self.base_url.startswith(("http://", "https://")):
            raise ConfigError(f"model.base_url: must start with http:// or https://, got {self.base_url!r}")
        _bool("model.allow_remote_url", self.allow_remote_url)
        try:
            parts = urlsplit(self.base_url)
            host, _port = parts.hostname, parts.port
        except ValueError:
            raise ConfigError("model.base_url: not a valid URL") from None
        if not host:
            raise ConfigError("model.base_url: has no host name")
        if parts.username is not None or parts.password is not None:
            # not echoed: a key must not end up in an error message
            raise ConfigError("model.base_url: must not contain a user name or password; use model.api_key_env")
        if not self.allow_remote_url and not is_private_host(host):
            raise ConfigError(
                f"model.base_url: host {host!r} is not loopback or on a private network, and the harness "
                "sends screenshots there. Use the server's IP address, or set model.allow_remote_url = true "
                "if you mean it."
            )
        _set(self, "name", _str("model.name", self.name))
        _set(self, "temperature", _float("model.temperature", self.temperature, lo=0.0))
        _set(self, "max_tokens", _int("model.max_tokens", self.max_tokens, 1))
        _str("model.thinking", self.thinking)
        if self.thinking not in THINKING_LEVELS:
            raise ConfigError(f"model.thinking: must be one of {', '.join(THINKING_LEVELS)}, got {self.thinking!r}")
        _set(self, "request_timeout_s", _float("model.request_timeout_s", self.request_timeout_s, lo=0.0, lo_open=True))
        _bool("model.json_schema", self.json_schema)
        _str("model.thinking_style", self.thinking_style)
        if self.thinking_style not in THINKING_STYLES:
            raise ConfigError(
                f"model.thinking_style: must be one of {', '.join(THINKING_STYLES)}, got {self.thinking_style!r}"
            )
        if self.thinking_style == "none" and self.thinking != "off":
            raise ConfigError(
                f"model.thinking: {self.thinking!r} cannot be sent when model.thinking_style is 'none'; "
                "choose a thinking_style the runtime understands, or set thinking = \"off\""
            )
        if not isinstance(self.api_key_env, str):
            raise ConfigError("model.api_key_env: expected a string (the name of an environment variable)")
        if self.api_key_env and not _ENV_NAME.match(self.api_key_env):
            # the value is not echoed: someone may have pasted the key itself
            raise ConfigError(
                "model.api_key_env: must be the NAME of an environment variable (letters, digits, underscore), "
                "not the key. Leave it empty for a server without a key."
            )
        _set(self, "connection_retries", _int("model.connection_retries", self.connection_retries, 0, 5))
        _set(self, "outage_wait_s", _float("model.outage_wait_s", self.outage_wait_s, lo=0.0))
        _bool("model.stream", self.stream)
        _set(self, "thinking_max_tokens", _int("model.thinking_max_tokens", self.thinking_max_tokens, 0))
        _bool("model.thinking_loop_cut", self.thinking_loop_cut)
        _str("model.thinking_reflections", self.thinking_reflections)
        if self.thinking_reflections not in THINKING_REFLECTIONS:
            raise ConfigError(
                f"model.thinking_reflections: must be one of {', '.join(THINKING_REFLECTIONS)}, "
                f"got {self.thinking_reflections!r}"
            )
        if isinstance(self.provider, str) or not isinstance(self.provider, (list, tuple)):
            raise ConfigError(f"model.provider: expected a list of provider names, got {self.provider!r}")
        _set(self, "provider", tuple(_str(f"model.provider[{i}]", p).strip() for i, p in enumerate(self.provider)))
        if any(not p for p in self.provider):
            raise ConfigError("model.provider: a provider name is empty")
        # --- WP3.11: the codex_cli backend (begin) ---
        _str("model.backend", self.backend)
        if self.backend not in BACKENDS:
            raise ConfigError(f"model.backend: must be one of {', '.join(BACKENDS)}, got {self.backend!r}")
        _set(self, "codex_path", _str("model.codex_path", self.codex_path).strip())
        if not isinstance(self.reasoning_effort, str):
            raise ConfigError(f"model.reasoning_effort: expected a string, got {self.reasoning_effort!r}")
        _set(self, "reasoning_effort", self.reasoning_effort.strip())
        if self.reasoning_effort and self.reasoning_effort not in CODEX_EFFORTS:
            raise ConfigError(f"model.reasoning_effort: must be one of {', '.join(CODEX_EFFORTS)} or empty, "
                              f"got {self.reasoning_effort!r}")
        if self.backend == "http":
            if self.reasoning_effort:
                raise ConfigError('model.reasoning_effort: only used with model.backend = "codex_cli"; for an HTTP '
                                  "server set model.thinking")
        else:
            if not self.allow_remote_url:
                raise ConfigError('model.backend = "codex_cli" sends the prompt and screenshot to OpenAI through the '
                                  "Codex CLI; set model.allow_remote_url = true if you mean it")
            if self.api_key_env:
                raise ConfigError('model.api_key_env: must be empty with model.backend = "codex_cli", which uses the '
                                  "Codex CLI's own login (the subscription), never a key")
            if self.provider:
                raise ConfigError('model.provider: OpenRouter only; not used with model.backend = "codex_cli"')
            if self.thinking_max_tokens:
                raise ConfigError('model.thinking_max_tokens: must be 0 with model.backend = "codex_cli", which '
                                  "cannot stop a call's thinking part way")
        # --- WP3.11 (end) ---


@dataclass(frozen=True)
class HelpConfig:
    """Which help the model gets. See the module docstring.

    Construct with a ``preset`` and any switch overrides; switches left as
    ``None`` take the preset's value. After construction every switch is a
    plain bool.
    """

    preset: str = "baseline"
    screenshot: bool | None = None
    ram_facts: bool | None = None
    dialog_text: bool | None = None
    action_feedback: bool | None = None
    loop_detection: bool | None = None
    notes: bool | None = None
    auto_advance_text: bool | None = None
    knowledge_base: bool | None = None
    reflection: bool | None = None
    commentary: bool | None = None
    side_goals: bool | None = None
    turn_summary: bool | None = None
    notes_review: bool | None = None
    grid_overlay: bool | None = None
    tile_grid: bool | None = None
    exploration_map: bool | None = None
    pathfinder: bool | None = None
    place_notes: bool | None = None
    walk_around: bool | None = None
    thinking_on_demand: bool | None = None
    explore_target: bool | None = None
    visit_record: bool | None = None
    goal_check: bool | None = None
    event_log: bool | None = None
    asked_line: bool | None = None
    goal_review: bool | None = None
    menu_choice: bool | None = None
    goal_ladder: bool | None = None
    explore_action: bool | None = None
    tips: bool | None = None
    character: bool | None = None
    naming: bool | None = None
    turn_action: bool | None = None
    goal_menu: bool | None = None
    recap: bool | None = None
    game_knowledge: bool | None = None
    intent: bool | None = None
    claim_check: bool | None = None
    clues: bool | None = None
    claim_test: bool | None = None
    battle_record: bool | None = None
    goal_tie: bool | None = None
    journey: bool | None = None
    catch_facts: bool | None = None      # WP8.53
    said_vs_pressed: bool | None = None  # WP8.54
    remedy_record: bool | None = None    # WP8.55
    matchup_record: bool | None = None   # WP8.52
    person_check: bool | None = None     # WP7.74
    progress_record: bool | None = None  # WP8.60
    local_ledger: bool | None = None     # WP7.81
    move_record: bool | None = None      # WP7.91
    obstacle_record: bool | None = None    # WP7.90
    obstacle_contrast: bool | None = None  # WP7.90

    def __post_init__(self) -> None:
        _str("help.preset", self.preset)
        if self.preset not in PRESETS:
            raise ConfigError(f"help.preset: unknown preset {self.preset!r}, expected one of {', '.join(PRESETS)}")
        base = PRESETS[self.preset]
        choice_from_preset = self.menu_choice is None
        record_from_preset = self.battle_record is None
        for name in HELP_SWITCHES:
            value = getattr(self, name)
            _set(self, name, base[name] if value is None else _bool(f"help.{name}", value))
        if choice_from_preset and not self.dialog_text:
            _set(self, "menu_choice", False)    # the preset's own value never makes a config an error
        if record_from_preset:                  # on whenever its needs are on, whatever the preset (WP8.51)
            _set(self, "battle_record", bool(self.ram_facts and self.knowledge_base))
        unbuilt = [n for n in HELP_SWITCHES if n in NOT_IMPLEMENTED_SWITCHES and getattr(self, n)]
        if unbuilt:
            raise ConfigError(
                "help: switches turned on that are not implemented yet: "
                + ", ".join(f"help.{n}" for n in unbuilt)
                + f" (preset {self.preset!r}). Turn them off in [help] to run."
            )
        if not (self.screenshot or self.ram_facts or self.tile_grid):
            raise ConfigError(
                "help: the model would get no description of the game. Turn on at least one of "
                f"help.screenshot, help.ram_facts or help.tile_grid (preset {self.preset!r} with "
                "these overrides has all three off)."
            )
        if self.notes and self.knowledge_base:
            raise ConfigError(
                "help: help.notes and help.knowledge_base are both on. The knowledge base replaces the notes; "
                f"turn one of them off (preset {self.preset!r} has notes = {PRESETS[self.preset]['notes']})."
            )
        if self.reflection and not self.knowledge_base:
            raise ConfigError("help: help.reflection needs help.knowledge_base on, since it only updates the knowledge base.")
        if self.side_goals and not self.knowledge_base:
            raise ConfigError("help: help.side_goals needs help.knowledge_base on, since the side goals are kept in the knowledge base.")
        if self.pathfinder and not (self.ram_facts or self.tile_grid):
            raise ConfigError(
                "help: help.pathfinder needs help.ram_facts or help.tile_grid on, since a walk_to names a tile "
                "by coordinates the model sees only there."
            )
        if self.explore_target and not (self.pathfinder and self.exploration_map):
            raise ConfigError(
                "help: help.explore_target needs help.exploration_map and help.pathfinder on: the target comes from "
                "the exploration memory and is given as a tile to walk to"
            )
        if self.explore_action and not (self.pathfinder and self.exploration_map and self.loop_detection):
            raise ConfigError(
                "help: help.explore_action needs help.pathfinder, help.exploration_map and help.loop_detection on: "
                "the explore walk is the pathfinder's, its target comes from the exploration memory, and it is "
                "offered only after a stuck notice"
            )
        if self.visit_record and not self.exploration_map:
            raise ConfigError(
                "help: help.visit_record needs help.exploration_map on: the visits are part of the exploration memory"
            )
        if self.goal_check and not (self.knowledge_base and self.ram_facts):
            raise ConfigError(
                "help: help.goal_check needs help.knowledge_base and help.ram_facts on: it says what the game holds "
                "at the coordinates a goal names"
            )
        if self.asked_line and not self.ram_facts:
            raise ConfigError(
                "help: help.asked_line needs help.ram_facts on: what the game asked comes with a change read from "
                "the game's memory"
            )
        if self.goal_review and not self.reflection:
            raise ConfigError(
                "help: help.goal_review needs help.reflection on: the goals are gone through in the reflection"
            )
        if self.goal_ladder and not (self.knowledge_base and self.reflection and self.ram_facts and self.loop_detection):
            raise ConfigError(
                "help: help.goal_ladder needs help.knowledge_base, help.reflection, help.ram_facts and "
                "help.loop_detection on: it asks about the goals in place of the reflection an area notice or an "
                "escalation starts, and its evidence names places read from the game's memory"
            )
        if self.goal_ladder and self.goal_review:
            raise ConfigError(
                "help: help.goal_ladder and help.goal_review are both on. Each decides what becomes of a stalled "
                "goal in its own way; turn one of them off."
            )
        if self.goal_menu and not (self.knowledge_base and self.reflection and self.ram_facts and self.loop_detection):
            raise ConfigError(
                "help: help.goal_menu needs help.knowledge_base, help.reflection, help.ram_facts and "
                "help.loop_detection on: it asks about a goal in place of the reflection an area notice or an "
                "escalation starts, and its choices are made from texts read from the game's memory"
            )
        if self.goal_menu and self.goal_ladder:
            raise ConfigError(
                "help: help.goal_menu and help.goal_ladder are both on. Each decides what becomes of a stalled "
                "goal in its own way; turn one of them off."
            )
        if self.recap and not self.knowledge_base:
            raise ConfigError(
                "help: help.recap needs help.knowledge_base on: the recaps of earlier play are shown after the goals"
            )
        if self.intent and not self.knowledge_base:
            raise ConfigError(
                "help: help.intent needs help.knowledge_base on: the step serves one of the goals and is kept "
                "with them"
            )
        if self.person_check and not (self.knowledge_base and self.ram_facts):
            raise ConfigError(
                "help: help.person_check needs help.knowledge_base and help.ram_facts on: the notes it checks are in "
                "the knowledge base, and who the player talked to is read from the game's memory"
            )
        if self.local_ledger and not (self.exploration_map and self.pathfinder):
            raise ConfigError(
                "help: help.local_ledger needs help.exploration_map and help.pathfinder on: what it says of this place "
                "comes from the exploration memory and the walks the pathfinder finds"
            )
        if self.local_ledger and self.explore_action:
            raise ConfigError(
                "help: help.local_ledger and help.explore_action are both on. An explore walks to the plain exploration "
                "target, which the ledger replaces; turn one of them off."
            )
        if self.claim_check and not (self.knowledge_base and self.ram_facts):
            raise ConfigError(
                "help: help.claim_check needs help.knowledge_base and help.ram_facts on: the claims are found in "
                "the knowledge base, and what the game showed of a place names places read from the game's memory"
            )
        if self.claim_test and not (self.claim_check and self.pathfinder and self.exploration_map
                                    and self.loop_detection):
            raise ConfigError(
                "help: help.claim_test needs help.claim_check, help.pathfinder, help.exploration_map and "
                "help.loop_detection on: it tests one of the claims claim_check finds, the walk is the "
                "pathfinder's over ways in the exploration memory, and it is offered only after a stuck notice"
            )
        if self.battle_record and not (self.ram_facts and self.knowledge_base):
            raise ConfigError(
                "help: help.battle_record needs help.ram_facts and help.knowledge_base on: the record is shown in "
                "the facts, and only while one of the goals kept in the knowledge base is about catching"
            )
        if self.goal_tie and not (self.exploration_map and self.knowledge_base and self.ram_facts):
            raise ConfigError(
                "help: help.goal_tie needs help.exploration_map, help.knowledge_base and help.ram_facts on: the "
                "line sits beside the exploration target, is about the first of the goals kept in the knowledge "
                "base, and names places and steps the game showed"
            )
        if self.matchup_record and not (self.ram_facts and self.dialog_text):   # WP8.52
            raise ConfigError(
                "help: help.matchup_record needs help.ram_facts and help.dialog_text on: the line sits in the "
                "facts, and it counts only the battle messages the model was shown as text"
            )
        if self.journey and not (self.pathfinder and self.exploration_map):
            raise ConfigError(
                "help: help.journey needs help.pathfinder and help.exploration_map on: a journey is a go_to "
                "trip, and go_to follows the ways the exploration memory holds"
            )
        # --- WP8.53 to WP8.55 ---
        if self.catch_facts and not (self.ram_facts and self.knowledge_base):
            raise ConfigError(
                "help: help.catch_facts needs help.ram_facts and help.knowledge_base on: the lines are shown in the "
                "facts, and only while one of the goals kept in the knowledge base is about catching"
            )
        if self.said_vs_pressed and not self.action_feedback:
            raise ConfigError(
                "help: help.said_vs_pressed needs help.action_feedback on: the line is shown with the result of "
                "the last action"
            )
        if self.move_record and not (self.ram_facts and self.dialog_text):
            raise ConfigError(
                "help: help.move_record needs help.ram_facts and help.dialog_text on: the lines are shown in the "
                "facts, only on the screens where a move is learned or forgotten, which the text on screen names"
            )
        if self.remedy_record and not self.ram_facts:
            raise ConfigError(
                "help: help.remedy_record needs help.ram_facts on: the line is shown in the facts, and what healed "
                "the party is read from the game's memory"
            )
        # --- end WP8.53 to WP8.55 ---
        if self.progress_record and not self.ram_facts:
            raise ConfigError(
                "help: help.progress_record needs help.ram_facts on: what the player opened and whether it is still "
                "open is read from the game's memory"
            )
        if self.obstacle_record and not self.ram_facts:
            raise ConfigError(
                "help: help.obstacle_record needs help.ram_facts on: the tries and what changed between them are read "
                "from the game's memory"
            )
        if self.obstacle_contrast and not self.obstacle_record:
            raise ConfigError(
                "help: help.obstacle_contrast needs help.obstacle_record on: it adds a sentence to that record's section"
            )
        if self.naming and not self.dialog_text:
            raise ConfigError(
                "help: help.naming needs help.dialog_text on: the naming screen, and the name typed so far, "
                "are shown in the text on screen"
            )
        if self.event_log and not self.ram_facts:
            raise ConfigError(
                "help: help.event_log needs help.ram_facts on: the events are changes read from the game's memory"
            )
        if self.game_knowledge and not self.ram_facts:
            raise ConfigError(
                "help: help.game_knowledge needs help.ram_facts on: what the player learned is read from the "
                "game's memory and the text it showed"
            )
        if self.clues and not (self.dialog_text and self.action_feedback):
            raise ConfigError(
                "help: help.clues needs help.dialog_text and help.action_feedback on: the clue quotes texts the "
                "game showed, and it is shown with the result of the last action"
            )
        if self.menu_choice and not self.dialog_text:
            raise ConfigError(
                "help: help.menu_choice needs help.dialog_text on: the menu's entries, which a choose names, "
                "are listed in the text on screen"
            )
        if self.character and not (self.commentary and self.knowledge_base):
            raise ConfigError(
                "help: help.character needs help.commentary and help.knowledge_base on: the character speaks in "
                "the comment, and its sheet is kept in the knowledge base"
            )
        if self.walk_around and not self.pathfinder:
            raise ConfigError(
                "help: help.walk_around needs help.pathfinder on, since the way around is found and walked "
                "by the pathfinder."
            )
        if self.place_notes and not (self.knowledge_base and self.ram_facts):
            raise ConfigError(
                "help: help.place_notes needs help.knowledge_base on (the notes are kept there) and help.ram_facts "
                "on (the place a note belongs to is read from RAM; without the facts the notes would tell the "
                "model where it is)."
            )

    def switches(self) -> dict[str, bool]:
        """Final value of every switch, in the spec's order."""
        return {name: getattr(self, name) for name in HELP_SWITCHES}

    @property
    def overridden(self) -> tuple[str, ...]:
        """Switches whose final value differs from the preset's."""
        base = PRESETS[self.preset]
        return tuple(n for n in HELP_SWITCHES if getattr(self, n) != base[n])


@dataclass(frozen=True)
class PromptConfig:
    upscale: int = 3
    """Integer factor applied to the 240x160 screenshot."""
    history_length: int = 10
    """How many of the model's own last turns appear in the prompt. Always at
    least 1: the history is not a help switch."""
    episode_history_length: int = 20
    """While the adapter reports an episode (``Observation.episode``), the turns
    shown are extended back to the start of it, up to this many; never fewer than
    ``history_length``."""
    history_text_tokens: int = 80
    """Under ``dialog_text``: each history line carries the text that went by in
    that turn, cut past this many tokens (estimated), and the line says so."""
    reasoning_turns: int = 0
    """The newest this many lines of the recent turns that played a reply carry that reply's ``reasoning``,
    as the model's own words ('you thought "..." and asked ...'); 0 (default) shows none (WP8.30)."""
    reasoning_tokens: int = 60
    """Each reasoning shown in the recent turns (``reasoning_turns``) is cut past this many tokens, marked."""
    notes_cap_tokens: int = 600
    knowledge_max_entries: int = 200
    """Knowledge base: entries stored at most. A new entry past it is refused, or see ``knowledge_full``."""
    knowledge_full: str = "refuse"
    """Knowledge base at ``knowledge_max_entries`` (one of ``KNOWLEDGE_FULL``): ``refuse`` (default) refuses a new
    entry; ``archive`` (WP8.61) takes it and puts away the entry that has gone longest without being written, shown
    in full or recalled. One put away stays in ``knowledge.json``, is not listed by name, and comes back when it
    matches or is recalled. The model is told once per write."""
    knowledge_entry_tokens: int = 60
    """Knowledge base: an entry's text (and each goal) is cut past this many tokens."""
    knowledge_shown_tokens: int = 600
    """Knowledge base: budget for the goals and the entries shown on a turn."""
    comment_tokens: int = 60
    """Commentary: a comment is cut past this many tokens (estimated), and the model is told."""
    reflection_interval: int = 40
    """Reflection: turns without a reflection after which one is made anyway."""
    reflection_max_tokens: int = 600
    """Reflection: output token cap of the reflection call (replaces model.max_tokens)."""
    reflection_transcript_tokens: int = 1500
    """Reflection: budget for what happened since the last reflection; the oldest turns go first."""
    reflection_knowledge_tokens: int = 2000
    """Reflection: budget for the goals and entries shown in the reflection call."""
    knowledge_restate_share: float = 0.5
    """Knowledge base: a write (an entry or a place note) that is a copy of the running status
    (``memory.copies_status``) is refused when at least this share of its words and numbers also occur in
    the facts shown on that turn (``memory.restate_share``). 0 turns the rule off; it does nothing while the facts are not shown."""
    place_notes_max: int = 10
    """Place notes: notes kept per place; at the cap the oldest is dropped."""
    place_note_tokens: int = 40
    """Place notes: a note is cut past this many tokens (estimated), and the model is told."""
    hint_turns: int = 10
    """An operator's hint is shown in this many of the model's prompts (counting turns in which the server
    answered), each time labelled with the turn it was given on. 1 shows it once. A hint may set its own
    count with a line ``turns: N`` (``loop.hint_text_and_turns``). 3 until Dec 6, 2026: the user found that
    one errand (putting a Pokémon first in the party) spans more turns than that."""
    target_with_goals: bool = False
    """With ``help.explore_target`` and ``help.knowledge_base``: show the exploration target's line as
    the last line of "Your goals" and not at the end of "Explored so far". The words do not change."""
    goal_stale_turns: int = 0
    """Knowledge base: a goal (or side goal) written this many turns ago or more says so after it in the
    prompt and asks whether it is still not done. 0 (the default since WP4.10) turns that off: at 60 the
    tail showed on 55 to 66% of the logged prompts and did not help. The ages stay in the reflection
    and the escalation."""
    comments_in_history: bool = False
    """Commentary: show the model's own comments back in its turn history ("Your comment: ..."). Off by
    default since WP4.10: a small model quoted its own earlier comment as evidence and kept a false
    belief alive for 17 turns. The comment is still parsed, logged and sent to the window."""
    map_style: str = "grid"
    """How the adapter writes its text map: a name the adapter knows (the Gen 3 adapter: ``grid``,
    ``spans``, ``sparse``, ``rays``, ``cells``, ``compass``; see ``tilemap.STYLES``). Handed to the
    adapter when it is made; an adapter with one style ignores it."""
    next_turns: int = 5
    """Knowledge base: a reply's or a reflection's ``next`` (what the model said it would do differently)
    is shown, labelled, in this many of the following prompts. 0 never shows it (it is still stored,
    logged and quoted at the next escalation)."""
    next_tokens: int = 40
    """Knowledge base: ``next`` is cut past this many tokens (estimated), and the model is told."""
    goal_review_keeps: int = 3
    """Goal review (``help.goal_review``): a goal kept through this many reviews in a row, with no
    progress between them (no milestone, and new things met on fewer than ``goal_review_new_share`` of
    the turns), is at the limit at the next review: ``keep`` is then taken only with a ``next`` that is not
    the plan written when it was last kept. 0: no limit."""
    goal_review_turns: int = 0
    """Goal review: the reviews in a row must also span this many turns before the goal is at the limit
    (0: off). Notices bring reviews in bursts: four were seen within 17 turns."""
    goal_review_new_share: float = 0.34
    """Goal review: the stretch since the last review counts as progress when the stuck detector's
    novelty was new on at least this share of its counted turns. At 1/6 (the area notice's own measure)
    the goal that held a 9B model for 140 turns would have reached the limit once, after 125 turns."""
    choice_types: bool = False
    """Under ``menu_choice``: whether a list of moves names every move's type. The game shows a type
    only for the move under the cursor, so False is the list with nothing the screen does not show."""
    goal_review_limit: str = "plan"
    """Goal review: what a goal at the limit needs. ``plan``: a ``keep`` with a new ``next``. ``drop``: no
    ``keep`` at all; the model answers ``done`` or ``drop``, and a goal still kept (or unanswered) after the
    follow-up is set aside by the harness, and may not come back in other words until there is progress."""
    ladder_min_age: int = 30
    """Goal ladder (``help.goal_ladder``): a goal is asked about only once it is this many turns old (from
    the turn it was first written, kept through rewordings)."""
    ladder_gap: int = 30
    """Goal ladder: turns before the same goal is asked about again."""
    ladder_limit: int = 2
    """Goal ladder: a goal that reaches the last question this many times with the same story mark
    (``Observation.story_mark``: the game's story did not move on between) is made to wait by the harness."""
    ladder_max_tokens: int = 150
    """Goal ladder: output token cap of each question's call (thinking is off for them)."""
    explore_turns: int = 2
    """Under ``help.explore_action``: the explore action is offered on a turn that shows a stuck notice
    and on this many turns after it (0: on the notice's turn only), unless one explore walks first."""
    ladder_unreal: bool = False
    """Goal ladder: ask the "not real?" question (did anything in the game ask for this goal; yes sets it
    aside and refuses it until the game changes). Off by default: in the first bench trials (Dec 2, 2026)
    the 12B answered yes all 7 times it was asked, of its own exploring goals too, and was then refused
    when it wrote them again."""
    menu_min_age: int = 30
    """Goal menu (``help.goal_menu``): the goal asked about must be at least this many turns old (from the turn
    it was first written, kept through rewordings)."""
    menu_gap: int = 30
    """Goal menu: turns after a menu before another is asked."""
    menu_max_tokens: int = 150
    """Goal menu: output token cap of the menu's call (thinking is off for it)."""
    menu_candidates: int = 3
    """Goal menu: goals offered at most besides "keep it" and "write your own" (at most 6)."""
    game_knowledge_tokens: int = 400
    """Under ``help.game_knowledge``: about how many tokens the section "What you have learned in this game"
    may take (the adapter ranks what it knows and leaves out what does not fit, counted in one line)."""
    tips: tuple[str | Tip, ...] = ()
    """Under ``help.tips``: sentences of game knowledge from the person running the game, shown as they are,
    one line each, in every prompt ("Tips from the person running this game"). Part of the config, so a run's
    ``config.toml`` records them; never cut and never counted as an operator's hint. A list that is not
    empty needs the switch on, and the switch needs a list that is not empty. An item is a string, or a
    table ``{ text = "...", places = ["Mt. Moon"] }`` shown only on turns in those places (WP8.29)."""
    tips_voice: str = DEFAULT_VOICE
    """The title of the tips section (config and operator tips): ``"operator"`` ("Tips from the person running
    this game"), ``"thought"`` ("A thought comes to you"), ``"voice"`` ("A voice from the deep tells you"),
    ``"memory"`` ("Something your grandma told you comes back to you"), or any other text, used as the title
    as written (``harness.core.tips.tips_title``)."""
    recap_entries: int = 4
    """Recaps (``help.recap``, WP8.34): how many recaps of earlier stretches "What you did earlier" shows,
    oldest first, the newest last."""
    recap_turns: int = 50
    """Recaps: a stretch closes after this many turns (and at a milestone), as the story's do."""
    recap_source: str = "harness"
    """Recaps: ``harness`` (built from the turn records, no model call) or ``model`` (the story call in its
    recap style; a failed call shows the harness's recap of that stretch)."""
    recap_tokens: int = 90
    """Recaps: a harness recap is held to about this many tokens (estimated); its least important parts go first."""
    recap_max_tokens: int = 200
    """Recaps: output token cap of the model's recap call (``recap_source = "model"``)."""
    step_turns: int = 30
    """Intent (``help.intent``, WP8.37): the model's current step ends after it has been shown on this many free
    turns (no battle or other episode, no text on screen) with no new step, and the next prompt says so once.
    0: it never runs out."""
    claim_test_turns: int = 2
    """``help.claim_test`` (WP8.43): a claim's test, offered on a turn that shows a stuck notice, stays offered
    on this many turns after it (0: on the notice's turn only), unless a test walks first."""
    claim_test_cooldown: int = 100
    """``help.claim_test``: turns before the same claim is offered again, and turns a claim's line carries
    what its test showed ("Tested on turn N: ...")."""
    move_record_scope: str = "game"
    """The move record (``help.move_record``, WP7.91): ``game`` counts every battle since the record began,
    ``recent`` only the Pokémon's last ``move_record_battles`` trainer battles in which it used a move (the user's
    worry of Dec 14, 2026: a lifetime count may hold on to outgrown moves; the two are to be measured)."""
    move_record_battles: int = 4
    """The move record's ``recent`` scope: how many trainer battles."""
    journey_turns: int = 30
    """``help.journey`` (WP8.47): a journey ends after this many model turns with no exit crossed toward it."""
    claim_expiry_turns: int = 0
    """``help.claim_check`` (WP8.38): an entry holding a negative route claim whose line says the game showed
    something there not tried yet, last written this many turns ago or more, is left out of "What you know that
    matches now" (it stays in memory, listed by name). 0: never."""
    memory_names: bool = True
    """List the names of the entries not shown in full ("Other things you know (names only)"). False: one line
    that counts them (WP8.38; in Qwen 4's long game the list cost about 1,600 tokens a prompt)."""
    reply_rescue: bool = True
    """A reply that is not JSON alone but holds exactly one complete JSON object (prose before it, a
    code fence after a sentence) is used, and the turn record says it was rescued. False keeps the
    strict rule: such a reply is ``not_json``."""

    def __post_init__(self) -> None:
        _set(self, "upscale", _int("prompt.upscale", self.upscale, 1, 16))
        _set(self, "history_length", _int("prompt.history_length", self.history_length, 1))
        _set(self, "notes_cap_tokens", _int("prompt.notes_cap_tokens", self.notes_cap_tokens, 1))
        for name in (
            "knowledge_max_entries",
            "knowledge_entry_tokens",
            "knowledge_shown_tokens",
            "comment_tokens",
            "episode_history_length",
            "history_text_tokens",
            "reasoning_tokens",
            "reflection_interval",
            "reflection_max_tokens",
            "reflection_transcript_tokens",
            "reflection_knowledge_tokens",
            "place_notes_max",
            "place_note_tokens",
            "hint_turns",
            "next_tokens",
            "game_knowledge_tokens",
        ):
            _set(self, name, _int(f"prompt.{name}", getattr(self, name), 1))
        share = _float("prompt.knowledge_restate_share", self.knowledge_restate_share, lo=0.0)
        if share > 1:
            raise ConfigError(f"prompt.knowledge_restate_share: must be at most 1, got {share}")
        _set(self, "knowledge_restate_share", share)
        if self.knowledge_full not in KNOWLEDGE_FULL:
            raise ConfigError(f'prompt.knowledge_full: must be "refuse" or "archive", got {self.knowledge_full!r}')
        _set(self, "goal_stale_turns", _int("prompt.goal_stale_turns", self.goal_stale_turns, 0))
        _set(self, "next_turns", _int("prompt.next_turns", self.next_turns, 0))
        _set(self, "reasoning_turns", _int("prompt.reasoning_turns", self.reasoning_turns, 0))
        _set(self, "goal_review_keeps", _int("prompt.goal_review_keeps", self.goal_review_keeps, 0))
        _set(self, "goal_review_turns", _int("prompt.goal_review_turns", self.goal_review_turns, 0))
        new_share = _float("prompt.goal_review_new_share", self.goal_review_new_share, lo=0.0)
        if new_share > 1:
            raise ConfigError(f"prompt.goal_review_new_share: must be at most 1, got {new_share}")
        _set(self, "goal_review_new_share", new_share)
        _set(self, "explore_turns", _int("prompt.explore_turns", self.explore_turns, 0))
        _set(self, "ladder_min_age", _int("prompt.ladder_min_age", self.ladder_min_age, 0))
        _set(self, "ladder_gap", _int("prompt.ladder_gap", self.ladder_gap, 0))
        _set(self, "ladder_limit", _int("prompt.ladder_limit", self.ladder_limit, 1))
        _set(self, "ladder_max_tokens", _int("prompt.ladder_max_tokens", self.ladder_max_tokens, 1))
        _bool("prompt.ladder_unreal", self.ladder_unreal)
        _set(self, "menu_min_age", _int("prompt.menu_min_age", self.menu_min_age, 0))
        _set(self, "menu_gap", _int("prompt.menu_gap", self.menu_gap, 0))
        _set(self, "menu_max_tokens", _int("prompt.menu_max_tokens", self.menu_max_tokens, 1))
        _set(self, "menu_candidates", _int("prompt.menu_candidates", self.menu_candidates, 1, 6))
        _set(self, "recap_entries", _int("prompt.recap_entries", self.recap_entries, 1, 20))
        _set(self, "recap_turns", _int("prompt.recap_turns", self.recap_turns, 2))
        _set(self, "recap_tokens", _int("prompt.recap_tokens", self.recap_tokens, 20))
        _set(self, "recap_max_tokens", _int("prompt.recap_max_tokens", self.recap_max_tokens, 16))
        _set(self, "step_turns", _int("prompt.step_turns", self.step_turns, 0))
        _set(self, "claim_expiry_turns", _int("prompt.claim_expiry_turns", self.claim_expiry_turns, 0))
        _set(self, "claim_test_turns", _int("prompt.claim_test_turns", self.claim_test_turns, 0))
        _set(self, "claim_test_cooldown", _int("prompt.claim_test_cooldown", self.claim_test_cooldown, 1))
        _set(self, "journey_turns", _int("prompt.journey_turns", self.journey_turns, 1))
        _set(self, "move_record_battles", _int("prompt.move_record_battles", self.move_record_battles, 1))
        if self.move_record_scope not in ("game", "recent"):
            raise ConfigError(f'prompt.move_record_scope: must be "game" or "recent", got {self.move_record_scope!r}')
        _bool("prompt.memory_names", self.memory_names)
        if self.recap_source not in ("harness", "model"):
            raise ConfigError(f'prompt.recap_source: must be "harness" or "model", got {self.recap_source!r}')
        _bool("prompt.reply_rescue", self.reply_rescue)
        _bool("prompt.target_with_goals", self.target_with_goals)
        _bool("prompt.comments_in_history", self.comments_in_history)
        _str("prompt.map_style", self.map_style)
        _set(self, "tips", _config_tips("prompt.tips", self.tips))
        voice = _str("prompt.tips_voice", self.tips_voice)
        if "\n" in voice or "\r" in voice:
            raise ConfigError("prompt.tips_voice: one line")
        _set(self, "tips_voice", " ".join(voice.split()))
        if self.goal_review_limit not in ("plan", "drop"):
            raise ConfigError(f'prompt.goal_review_limit: must be "plan" or "drop", got {self.goal_review_limit!r}')


@dataclass(frozen=True)
class StuckConfig:
    level1_window: int = 10
    """Level 1 looks at this many most recent turns..."""
    level1_count: int = 3
    """...and nudges when the current fingerprint occurs this often."""
    level2_turns: int = 150
    """Turns without progress before the level 2 ("rethink") signal. A signal for the logs only: the
    loop makes no call for it; the rethink it performs is the escalation (``escalation_notices``)."""
    level3_turns: int = 500
    """Turns without progress before asking for help."""
    level3_pauses: bool = False
    """Pause at level 3 instead of playing on."""
    area_turns: int = 12
    """The area notice looks at this many of the latest turns, and waits this many
    turns between two notices."""
    area_min_new: int = 2
    """...and fires when fewer than this many of those turns brought anything new
    (a new place stood in, new text, a change in a battle, the party, money or the bag)."""
    escalation_notices: int = 3
    """A notice (a level 1 nudge or an area notice) that is the this-many-th within the last
    ``escalation_turns`` turns is an escalation: the model ignored the earlier ones. The next
    escalation needs this many fresh notices again."""
    escalation_turns: int = 30
    """The window of the escalation rule, in turns; also how many of the latest turns the escalated
    notice describes."""
    journey_quiet_turns: int = 5
    """While a ``go_to`` journey is open (WP8.47) and an exit toward it was crossed within this many model turns, the
    area notice and the escalation are held (0: never). Under ``help.journey`` only until WP7.89, in every run since
    (``harness.core.loop``, "A journey")."""

    def __post_init__(self) -> None:
        _set(self, "level1_window", _int("stuck.level1_window", self.level1_window, 2))
        _set(self, "level1_count", _int("stuck.level1_count", self.level1_count, 2))
        _set(self, "level2_turns", _int("stuck.level2_turns", self.level2_turns, 1))
        _set(self, "level3_turns", _int("stuck.level3_turns", self.level3_turns, 1))
        _bool("stuck.level3_pauses", self.level3_pauses)
        _set(self, "area_turns", _int("stuck.area_turns", self.area_turns, 1))
        _set(self, "area_min_new", _int("stuck.area_min_new", self.area_min_new, 1))
        _set(self, "escalation_notices", _int("stuck.escalation_notices", self.escalation_notices, 2))
        _set(self, "escalation_turns", _int("stuck.escalation_turns", self.escalation_turns, 2))
        _set(self, "journey_quiet_turns", _int("stuck.journey_quiet_turns", self.journey_quiet_turns, 0))
        if self.escalation_notices > self.escalation_turns:
            raise ConfigError(
                f"stuck.escalation_notices: {self.escalation_notices} is larger than stuck.escalation_turns "
                f"({self.escalation_turns})"
            )
        if self.level1_count > self.level1_window:
            raise ConfigError(
                f"stuck.level1_count: {self.level1_count} is larger than stuck.level1_window ({self.level1_window})"
            )
        if self.area_min_new > self.area_turns:
            raise ConfigError(
                f"stuck.area_min_new: {self.area_min_new} is larger than stuck.area_turns ({self.area_turns})"
            )
        if self.level3_turns <= self.level2_turns:
            raise ConfigError(
                f"stuck.level3_turns: {self.level3_turns} must be greater than stuck.level2_turns ({self.level2_turns})"
            )


@dataclass(frozen=True)
class StoryConfig:
    """The running story of a trial (see ``harness.core.story``): short entries the model writes
    about what happened, for the people who read the run afterwards. Never shown to the model
    that plays."""

    enabled: bool = False
    """Write the story during the run (``run --story`` turns it on)."""
    interval_turns: int = 50
    """A stretch of play is closed after this many turns (and at a milestone) and gets one entry."""
    max_tokens: int = 300
    """Output token cap of one story call (replaces model.max_tokens)."""
    digest_tokens: int = 3000
    """The digest of a stretch is held to about this many tokens (estimated)."""
    recent_entries: int = 3
    """How many of the latest entries the story prompt shows, so the next one continues and does not repeat."""

    def __post_init__(self) -> None:
        _set(self, "enabled", _bool("story.enabled", self.enabled))
        _set(self, "interval_turns", _int("story.interval_turns", self.interval_turns, 1))
        _set(self, "max_tokens", _int("story.max_tokens", self.max_tokens, 16))
        _set(self, "digest_tokens", _int("story.digest_tokens", self.digest_tokens, 200))
        _set(self, "recent_entries", _int("story.recent_entries", self.recent_entries, 0))


def _lines(label: str, v: Any, cap_tokens: int, most: int) -> tuple[str, ...]:
    """A list of short texts (``character.presets``): each one line, not empty, about ``cap_tokens`` at most."""
    items = _tips(label, v)
    if len(items) > most:
        raise ConfigError(f"{label}: at most {most} items, got {len(items)}")
    for i, item in enumerate(items):
        if len(item) > cap_tokens * 4:
            raise ConfigError(f"{label}[{i}]: too long ({len(item)} characters); keep it to about {cap_tokens * 4}")
    return items


MONOLOGUE_LEVELS = ("moments", "low", "high", "always")
"""The values of ``[character] monologue`` (``harness.core.monologue``); the first is the default."""


@dataclass(frozen=True)
class CharacterConfig:
    """The ``character`` help switch (WP8.21): a character sheet the model writes itself and plays in its
    comments. See ``harness.core.character``. Only read with the switch on."""

    sheet_tokens: int = 200
    """The sheet is cut past this many tokens (estimated), at a whole sentence where it can be: it is shown every
    turn. The sheet call asks for half as many words. 150 before WP8.22, whose sheet has six parts."""
    voice: str = ""
    """A voice chosen by the person running the game (one line), or empty: the model then invents its own.
    With a voice the model writes the rest of the sheet around it."""
    presets: tuple[str, ...] = ()
    """Short character outlines (one line each, at most 8) the model may take, mix or ignore."""
    backstory: bool = True
    """Ask, in the sheet's Who part, for a sentence on why the character plays."""
    comment_tokens: int = 80
    """Replaces ``prompt.comment_tokens`` with the switch on: a comment in a voice runs longer than a plain one."""
    max_tokens: int = 500
    """Output token cap of the call that writes the sheet (replaces model.max_tokens)."""
    comments_in_history: bool = True
    """Replaces ``prompt.comments_in_history`` with the switch on (WP8.22): the model's own comments are
    shown in its recent turns, so a character remembers what it said. False shows them only when
    ``prompt.comments_in_history`` is true. See ``comments_in_history``."""
    said_here: int = 3
    """With the switch on and ``help.ram_facts``: "What you said here before" lists at most this many of the
    model's earlier comments made in the current place (older than the turns shown in its recent turns),
    newest first. 0 never shows it (the comments are still kept)."""
    quiet_turns: int = 15
    """With the switch on the comment is optional (the user's wish of Dec 3, 2026: a line after every step was
    too much). After this many answered turns in a row with no comment, the next prompt invites one, once; the
    count then starts again. 0 never invites."""
    min_gap: int = 3
    """With the switch on (WP8.23): a comment fewer than this many turns after the last one shown, on a turn that
    is no moment the loop can see (a moment the prompt asked about, a stuck notice, a new place, a change of
    goals), is held: logged, but not shown to the people watching nor back to the model. Haiku and Gemma 26B
    commented on 50 of 50 turns under a field that asked for comments at moments only. 0 holds none."""
    monologue: str = "moments"
    """How much the character speaks (the user's decision of Dec 15, 2026; ``harness.core.monologue``):
    ``moments`` (the default, the behaviour of WP8.22 and WP8.23: the comment rule's own list, and a comment asked
    after a conversation, a battle turn or a battle's end), ``low`` (asked only at big moments: a battle ended, a
    place first come to, a badge, a new member of the team; no invitation after quiet turns), ``high`` (``low``'s
    moments, a battle beginning, a first conversation with someone, an item got, one of the team fainting, a
    catch) or ``always`` (asked after every turn that did something: all but plain walks over ground walked before
    with nothing new; ``min_gap`` holds nothing). Asked, never required: a reply without the comment is valid and
    plays. "No comments at all" is the ``character`` switch off; ``off`` here is an error that says so (the app's
    choice "off" turns the switch off)."""

    def __post_init__(self) -> None:
        _set(self, "sheet_tokens", _int("character.sheet_tokens", self.sheet_tokens, 30, 600))
        _bool("character.comments_in_history", self.comments_in_history)
        _set(self, "said_here", _int("character.said_here", self.said_here, 0, 10))
        _set(self, "quiet_turns", _int("character.quiet_turns", self.quiet_turns, 0))
        _set(self, "min_gap", _int("character.min_gap", self.min_gap, 0, 50))
        if self.monologue == "off":
            raise ConfigError('character.monologue: "off" is no character at all: set help.character = false instead')
        if self.monologue not in MONOLOGUE_LEVELS:
            raise ConfigError(f"character.monologue: expected one of {', '.join(MONOLOGUE_LEVELS)}, got {self.monologue!r}")
        if not isinstance(self.voice, str):
            raise ConfigError(f"character.voice: expected a string, got {self.voice!r}")
        voice = self.voice.strip()
        if "\n" in voice or "\r" in voice:
            raise ConfigError("character.voice: one line; describe the voice in a sentence or two")
        if len(voice) > 400:
            raise ConfigError(f"character.voice: too long ({len(voice)} characters); keep it to about 400")
        _set(self, "voice", voice)
        _set(self, "presets", _lines("character.presets", self.presets, 60, 8))
        _bool("character.backstory", self.backstory)
        _set(self, "comment_tokens", _int("character.comment_tokens", self.comment_tokens, 1))
        _set(self, "max_tokens", _int("character.max_tokens", self.max_tokens, 50))


@dataclass(frozen=True)
class WalkConfig:
    """Numbers for the ``walk_around`` help switch."""

    around_steps_per_press: float = 2.0
    """A way around may be at most this many steps per press of the blocked run (plus
    ``around_extra_steps``); a longer one is not what the model meant, and the run stays blocked.
    2 and 4 accept 218 and refuse 125 of the 343 blocked runs of Nov 28 to 29 with a way around."""
    around_extra_steps: int = 4

    def __post_init__(self) -> None:
        _set(self, "around_steps_per_press", _float("walk.around_steps_per_press", self.around_steps_per_press, 0))
        _set(self, "around_extra_steps", _int("walk.around_extra_steps", self.around_extra_steps, 0))


@dataclass(frozen=True)
class RunConfig:
    scenario: str = "S1"
    """Scenario name; the runner checks it against the adapter's scenarios."""
    trials: int = 3
    extra_trials_on_split: int = 2
    """Extra trials when the result is split (some but not all passed)."""
    max_idle_frames: int = 600
    """Each trial idles a random 0..this many frames before its first turn."""
    checkpoint_interval: int = 50
    """Turns between checkpoints."""
    event_checkpoints: bool = True
    """Also save a checkpoint at moments a later test could start from (WP5.9: the adapter's
    ``save_moments`` and the core's stalls) and keep ``checkpoints/index.jsonl``, one line per checkpoint
    saved. Changes nothing in play."""
    event_checkpoint_gap: int = 25
    """Turns between two saves of the same common moment (a new map, a new part, a stall)."""
    event_checkpoint_max: int = 120
    """Most saves of common moments in one trial (0: no limit). Rare moments are always saved."""
    event_checkpoint_wait: int = 10
    """Turns a moment of the game as it is waits for a free turn end (no battle, menu or text) before it
    is given up."""
    rom_path: Path = Path("Pokemon Fire Red.gba")
    """May contain spaces. ``load_config`` resolves a relative path against
    the config file's directory, so after loading this is absolute."""
    runs_dir: Path = Path("runs")
    """Resolved like ``rom_path``."""
    saves_dir: Path = Path("saves")
    """Named saves (``python -m harness save``). Resolved like ``rom_path``; when a
    config file does not set it, it is ``saves`` beside ``runs_dir``."""
    base_seed: int = 0
    """Trial n samples with seed ``base_seed + n``. There is no other seed."""
    spend_limit_usd: float = 0.0
    """Most money the model calls of this run may cost, in US dollars (0: no limit; WP8.63,
    ``harness.core.spending``). When the next call could pass it the trial saves and stops."""
    spend_limit_includes_earlier: bool = False
    """Count what the runs this one was resumed from spent too, so the limit is the whole game's."""
    price_in_per_m: float = 0.0
    """Dollars per million prompt tokens, for a provider that reports no cost (only read under a limit)."""
    price_out_per_m: float = 0.0
    """The same for the tokens the model writes."""
    stop_on_cut_prompts: bool = False
    """Save and stop when the model server reads clearly less than it was sent, several turns in a row (WP8.64,
    ``harness.core.cut_prompts``): some programs drop what does not fit without an error."""
    states_dir: str = ""
    """Folder the scenarios' start states are taken from, in place of the adapter's own (the app makes them from
    the person's game file, WP8.63). Empty: the adapter's own. Resolved like ``rom_path``."""

    def __post_init__(self) -> None:
        _set(self, "scenario", _str("run.scenario", self.scenario))
        for key in ("spend_limit_usd", "price_in_per_m", "price_out_per_m"):
            _set(self, key, _float(f"run.{key}", getattr(self, key), 0.0))
        _set(self, "spend_limit_includes_earlier",
             _bool("run.spend_limit_includes_earlier", self.spend_limit_includes_earlier))
        _set(self, "stop_on_cut_prompts", _bool("run.stop_on_cut_prompts", self.stop_on_cut_prompts))
        _set(self, "trials", _int("run.trials", self.trials, 1))
        _set(self, "extra_trials_on_split", _int("run.extra_trials_on_split", self.extra_trials_on_split, 0))
        _set(self, "max_idle_frames", _int("run.max_idle_frames", self.max_idle_frames, 0))
        _set(self, "checkpoint_interval", _int("run.checkpoint_interval", self.checkpoint_interval, 1))
        _set(self, "event_checkpoints", _bool("run.event_checkpoints", self.event_checkpoints))
        _set(self, "event_checkpoint_gap", _int("run.event_checkpoint_gap", self.event_checkpoint_gap, 0))
        _set(self, "event_checkpoint_max", _int("run.event_checkpoint_max", self.event_checkpoint_max, 0))
        _set(self, "event_checkpoint_wait", _int("run.event_checkpoint_wait", self.event_checkpoint_wait, 0))
        _set(self, "rom_path", _path("run.rom_path", self.rom_path))
        _set(self, "runs_dir", _path("run.runs_dir", self.runs_dir))
        _set(self, "saves_dir", _path("run.saves_dir", self.saves_dir))
        _set(self, "base_seed", _int("run.base_seed", self.base_seed, 0, 2**32 - 1))
        if not isinstance(self.states_dir, str):
            raise ConfigError(f"run.states_dir: expected a folder's path, got {self.states_dir!r}")


@dataclass(frozen=True)
class Config:
    model: ModelConfig = field(default_factory=ModelConfig)
    help: HelpConfig = field(default_factory=HelpConfig)
    prompt: PromptConfig = field(default_factory=PromptConfig)
    stuck: StuckConfig = field(default_factory=StuckConfig)
    story: StoryConfig = field(default_factory=StoryConfig)
    character: CharacterConfig = field(default_factory=CharacterConfig)
    walk: WalkConfig = field(default_factory=WalkConfig)
    run: RunConfig = field(default_factory=RunConfig)

    def __post_init__(self) -> None:
        # The checks across sections: thinking on demand thinks at model.thinking; the tips switch shows
        # prompt.tips.
        if self.help.thinking_on_demand and self.model.thinking == "off":
            raise ConfigError(
                "help: help.thinking_on_demand needs model.thinking set to the level used when thinking is on "
                "(low, medium or high), not \"off\"."
            )
        if self.help.tips and not self.prompt.tips:
            raise ConfigError(
                "help: help.tips is on but prompt.tips is empty: give the tips as prompt.tips = [\"...\", ...]"
            )
        if self.prompt.tips and not self.help.tips:
            raise ConfigError(
                f"prompt.tips: {len(self.prompt.tips)} tip(s) given but help.tips is off (preset "
                f"{self.help.preset!r}); turn help.tips on to show them, or remove prompt.tips"
            )
        if (self.character.voice or self.character.presets) and not self.help.character:
            raise ConfigError(
                "character: a voice or presets are given but help.character is off; turn help.character on to use "
                "them, or remove them"
            )


def comments_in_history(config: Config) -> bool:
    """Whether the model's own comments are shown in its recent turns: ``prompt.comments_in_history``, or,
    with ``help.character`` on, ``character.comments_in_history`` (true by default: a character has to
    remember what it said; WP8.22). Only with ``help.commentary``."""
    if not config.help.commentary:
        return False
    if config.help.character:
        return config.prompt.comments_in_history or config.character.comments_in_history
    return config.prompt.comments_in_history


_SECTIONS: dict[str, type] = {
    "model": ModelConfig,
    "help": HelpConfig,
    "prompt": PromptConfig,
    "stuck": StuckConfig,
    "story": StoryConfig,
    "character": CharacterConfig,
    "walk": WalkConfig,
    "run": RunConfig,
}
_PATH_KEYS = ("rom_path", "runs_dir", "saves_dir")


# --------------------------------------------------------------------------
# Loading
# --------------------------------------------------------------------------


def _unknown(label: str, key: str, valid: list[str]) -> ConfigError:
    near = difflib.get_close_matches(key, valid, n=1)
    hint = f" Did you mean {near[0]!r}?" if near else ""
    return ConfigError(f"{label}: unknown key.{hint} Valid keys: {', '.join(valid)}")


def parse_config(data: Mapping[str, Any], base_dir: Path | str | None = None) -> Config:
    """Build a ``Config`` from parsed TOML data.

    ``run.rom_path``, ``run.runs_dir`` and ``run.saves_dir`` (set or defaulted)
    resolve against ``base_dir`` (default: the current directory) and are stored
    absolute; an unset ``saves_dir`` is ``saves`` beside ``runs_dir``.
    Raises ``ConfigError`` on anything invalid.
    """
    base = Path(base_dir) if base_dir is not None else Path.cwd()
    for key in data:
        if key not in _SECTIONS:
            raise _unknown(str(key), str(key), list(_SECTIONS))
    built: dict[str, Any] = {}
    for name, cls in _SECTIONS.items():
        raw = data.get(name, {})
        if not isinstance(raw, Mapping):
            raise ConfigError(f"{name}: expected a table, got {raw!r}")
        valid = [f.name for f in fields(cls)]
        for key in raw:
            if key not in valid:
                raise _unknown(f"{name}.{key}", str(key), valid)
        built[name] = cls(**raw)
    config = Config(**built)
    resolved = {
        key: Path(os.path.abspath(base / getattr(config.run, key).expanduser())) for key in _PATH_KEYS
    }
    run_table = data.get("run", {})
    if "saves_dir" not in run_table:  # unset: next to the runs folder
        resolved["saves_dir"] = resolved["runs_dir"].parent / "saves"
    if config.run.states_dir:
        resolved["states_dir"] = os.path.abspath(base / Path(config.run.states_dir).expanduser())
    return replace(config, run=replace(config.run, **resolved))


def load_config(path: Path | str) -> Config:
    """Read a TOML config file. Relative paths resolve against its directory."""
    path = Path(path)
    try:
        with open(path, "rb") as fh:
            data = tomllib.load(fh)
    except FileNotFoundError:
        raise ConfigError(f"{path}: config file not found") from None
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path}: not valid TOML: {exc}") from None
    try:
        return parse_config(data, base_dir=path.resolve().parent)
    except ConfigError as exc:
        raise ConfigError(f"{path}: {exc}") from None


def apply_overrides(config: Config, overrides: Mapping[str, Any]) -> Config:
    """A new ``Config`` with ``overrides`` applied, validated like a loaded file.

    Keys are ``"section.key"`` (``"run.trials"``, ``"model.name"``,
    ``"help.preset"``, ``"help.notes"`` ...). An unknown section or key, a wrong
    type or an out-of-range value raises ``ConfigError`` naming the key; nothing
    is half-applied. Because the result is an ordinary ``Config``, it is written
    to the run folder with every override in it.

    ``help.preset`` is special: naming a preset *replaces* the help section, so
    every switch takes the new preset's value, except those switches named in
    the same call. Switches the old config had changed from its old preset are
    not carried over (``--preset pixels_only`` means exactly ``pixels_only``).
    Without ``help.preset``, named switches change on top of the current ones.
    ``run.rom_path`` and ``run.runs_dir`` given as relative paths resolve
    against the current directory, as a command-line argument would.
    """
    given: dict[str, dict[str, Any]] = {}
    for dotted, value in overrides.items():
        section, sep, key = str(dotted).partition(".")
        if not sep or section not in _SECTIONS:
            raise ConfigError(f"{dotted}: unknown override; expected section.key with a section of: {', '.join(_SECTIONS)}")
        valid = [f.name for f in fields(_SECTIONS[section])]
        if key not in valid:
            raise _unknown(str(dotted), key, valid)
        if section == "run" and key in _PATH_KEYS and isinstance(value, (str, Path)) and str(value).strip():
            value = Path(os.path.abspath(Path(value).expanduser()))
        given.setdefault(section, {})[key] = value
    built: dict[str, Any] = {}
    for section, values in given.items():
        if section == "help" and "preset" in values:
            built[section] = HelpConfig(**values)
        else:
            built[section] = replace(getattr(config, section), **values)
    return replace(config, **built)


# --------------------------------------------------------------------------
# Writing
# --------------------------------------------------------------------------

_ESCAPES = {"\\": "\\\\", '"': '\\"', "\b": "\\b", "\t": "\\t", "\n": "\\n", "\f": "\\f", "\r": "\\r"}


def _toml_str(s: str) -> str:
    out = []
    for ch in s:
        if ch in _ESCAPES:
            out.append(_ESCAPES[ch])
        elif ord(ch) < 0x20 or ord(ch) == 0x7F:
            out.append(f"\\u{ord(ch):04x}")
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


def _toml_value(v: Any) -> str:
    if isinstance(v, (tuple, list)):
        return "[" + ", ".join(_toml_value(x) for x in v) + "]"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        return repr(v)
    if isinstance(v, Path):
        return _toml_str(str(v))
    if isinstance(v, str):
        return _toml_str(v)
    if isinstance(v, Tip):  # a config tip with places (WP8.29), as the inline table it was read from
        return "{ " + f"text = {_toml_str(v.text)}, places = {_toml_value(v.places)}" + " }"
    raise TypeError(f"cannot write {v!r} as TOML")


#: ``[run]`` keys written only when they are set: a config without a spending limit reads as it always did.
_WRITTEN_WHEN_SET = ("spend_limit_usd", "spend_limit_includes_earlier", "price_in_per_m", "price_out_per_m",
                     "stop_on_cut_prompts", "states_dir")


def to_toml(config: Config, provenance: Mapping[str, str] | None = None) -> str:
    """Render ``config`` as TOML that ``load_config`` reads back equal.

    ``provenance`` entries (for example the emulator core version) are written
    as ``# key: value`` comment lines at the top; they are not read back.
    """
    lines = ["# Resolved config for this run. Every help switch is listed with its final value."]
    for key, value in (provenance or {}).items():
        lines.append(f"# {' '.join(str(key).split())}: {' '.join(str(value).split())}")
    for name in _SECTIONS:
        section = getattr(config, name)
        lines += ["", f"[{name}]"]
        overridden = set(section.overridden) if isinstance(section, HelpConfig) else set()
        for f in fields(section):
            if name == "run" and f.name in _WRITTEN_WHEN_SET and getattr(section, f.name) == f.default:
                continue
            line = f"{f.name} = {_toml_value(getattr(section, f.name))}"
            if f.name in overridden:
                line += f"  # differs from preset {section.preset!r}"
            lines.append(line)
    return "\n".join(lines) + "\n"


def write_config(config: Config, path: Path | str, provenance: Mapping[str, str] | None = None) -> None:
    Path(path).write_text(to_toml(config, provenance), encoding="utf-8")
