"""What each help switch does, in one line, for the settings page (WP8.40).

``SWITCH_INFO`` has one entry per name in ``harness.core.config.HELP_SWITCHES`` (a test holds it to that, and holds
``needs`` and ``conflicts`` to what the config loader itself refuses). The config module's docstring keeps the long
account and the history of each switch; this table is the short one a person choosing switches reads.

``needs`` lists the switches a switch cannot run without: a name, or a tuple of names of which any one will do.
``needs_setting`` is a need outside ``[help]`` (a value of another section) in words. ``conflicts`` are switches
that may not be on with it. ``strong`` marks help that does a large part of the job for the model (it acts for it,
names where to go, or gives game knowledge): such help is tried only as its own measured condition.
"""
from __future__ import annotations

from dataclasses import dataclass

from harness.core.config import HELP_SWITCHES, NOT_IMPLEMENTED_SWITCHES, OPT_IN_SWITCHES, PRESETS

__all__ = ["GROUPS", "SWITCH_INFO", "SwitchInfo", "switch_rows"]

#: The groups of the settings page, in order: (key, title).
GROUPS: tuple[tuple[str, str], ...] = (
    ("sees", "What the model sees"),
    ("acts", "Help that acts for the model"),
    ("memory", "Memory and goals"),
    ("stuck", "Stuck handling"),
    ("character", "Character and story"),
)


@dataclass(frozen=True)
class SwitchInfo:
    group: str
    meaning: str
    needs: tuple[str | tuple[str, ...], ...] = ()
    needs_setting: str = ""
    conflicts: tuple[str, ...] = ()
    strong: bool = False


SWITCH_INFO: dict[str, SwitchInfo] = {
    "screenshot": SwitchInfo("sees", "The game's picture, upscaled, in every prompt."),
    "ram_facts": SwitchInfo("sees", "Facts read from the game's memory: place, position, party, bag, money, mode."),
    "dialog_text": SwitchInfo("sees", "The text on screen (dialogs, menus with the cursor, battle messages) and the text "
                                      "that went by during the last turn."),
    "action_feedback": SwitchInfo("sees", "A line after each action saying what the presses did (moved, blocked, a "
                                          "dialog opened...)."),
    "loop_detection": SwitchInfo("stuck", "Notices when the same screens come back or nothing new is met: a nudge, an "
                                          "area notice, escalations."),
    "notes": SwitchInfo("memory", "A free notepad the model writes to and sees every turn (the older memory).",
                        conflicts=("knowledge_base",)),
    "auto_advance_text": SwitchInfo("acts", "The harness pages through plain text by itself after the model's presses; "
                                            "it stops at questions and menus."),
    "knowledge_base": SwitchInfo("memory", "Goals and named memory entries the model writes and reads back; replaces "
                                           "the notepad.", conflicts=("notes",)),
    "reflection": SwitchInfo("memory", "Extra model calls at pauses (a battle ended, a milestone, every N turns) that "
                                       "update the goals and memory.", needs=("knowledge_base",)),
    "commentary": SwitchInfo("character", "An optional comment field in the reply, for the people watching."),
    "side_goals": SwitchInfo("memory", "A second, separate list of things to look at on the way.",
                             needs=("knowledge_base",)),
    "turn_summary": SwitchInfo("memory", "Not built: a summary of earlier turns."),
    "notes_review": SwitchInfo("memory", "Not built: a periodic review of the notes."),
    "grid_overlay": SwitchInfo("sees", "Not built: a grid drawn over the picture."),
    "tile_grid": SwitchInfo("sees", "A text map of the screen around the player, tile by tile."),
    "exploration_map": SwitchInfo("sees", "What the player has seen of the current place: exits, where used exits "
                                          "led, people, signs; the map with that memory."),
    "pathfinder": SwitchInfo("acts", "Reply items walk_to a tile and go_to a known place: the harness walks the way.",
                             needs=(("ram_facts", "tile_grid"),)),
    "place_notes": SwitchInfo("memory", "Short notes per place, shown while the player is there.",
                              needs=("knowledge_base", "ram_facts")),
    "walk_around": SwitchInfo("acts", "A run of direction presses blocked on the way is walked around to where it "
                                      "would have ended.", needs=("pathfinder",)),
    "thinking_on_demand": SwitchInfo("acts", "Play calls without thinking, except on turns with a notice or after an "
                                             "invalid reply.", needs_setting='model.thinking is not "off"'),
    "explore_target": SwitchInfo("sees", "One line naming where to explore next (a way out not used, a side not seen, "
                                         "ground not walked).", needs=("pathfinder", "exploration_map"), strong=True),
    "local_ledger": SwitchInfo("sees", "On the current visit to a place: a way out used before that came within reach when "
                                       "ground opened is the exploration target, and other places are not named while "
                                       "that or something left here holds.", needs=("pathfinder", "exploration_map"),
                               conflicts=("explore_action",)),   # WP7.81
    "visit_record": SwitchInfo("sees", "How often a place was visited and what happened there last time; the last "
                                       "places in order.", needs=("exploration_map",)),
    "goal_check": SwitchInfo("memory", "Under each goal with coordinates, what is at them now.",
                             needs=("knowledge_base", "ram_facts")),
    "event_log": SwitchInfo("sees", "A short list of the moments the game's state changed, with the game's own text.",
                            needs=("ram_facts",)),
    "asked_line": SwitchInfo("sees", "The newest thing the game asked the player to do, in its own words, while it "
                                     "still holds.", needs=("ram_facts",)),
    "goal_review": SwitchInfo("memory", "Each reflection must keep, finish or drop every goal with a reason; a goal "
                                        "kept too long without progress needs a new plan.", needs=("reflection",),
                              conflicts=("goal_ladder",)),
    "menu_choice": SwitchInfo("acts", "Reply item choose picks a menu entry by name; the harness moves the cursor and "
                                      "presses A.", needs=("dialog_text",)),
    "goal_ladder": SwitchInfo("memory", "Closed questions, one at a time, about a goal held long without getting "
                                        "anywhere, in place of a stuck reflection.",
                              needs=("knowledge_base", "reflection", "ram_facts", "loop_detection"),
                              conflicts=("goal_review", "goal_menu")),
    "explore_action": SwitchInfo("acts", "After a stuck notice only: reply item explore walks to the exploration "
                                         "target by itself.", needs=("pathfinder", "exploration_map", "loop_detection"),
                                 strong=True),
    "tips": SwitchInfo("sees", "Sentences of game knowledge from the person running the game, shown as written "
                               "(prompt.tips).", needs_setting="prompt.tips is not empty", strong=True),
    "character": SwitchInfo("character", "The model writes a character sheet and comments in its voice at moments "
                                         "worth one.", needs=("commentary", "knowledge_base")),
    "naming": SwitchInfo("acts", "Reply item type types a name on the naming screen and confirms it.",
                         needs=("dialog_text",)),
    "turn_action": SwitchInfo("acts", "Reply item turn makes the player face a direction without taking a step."),
    "goal_menu": SwitchInfo("memory", "A closed choice for a stalled goal: keep it, take one made from texts the "
                                      "prompt showed, or write one.",
                            needs=("knowledge_base", "reflection", "ram_facts", "loop_detection"),
                            conflicts=("goal_ladder",)),
    "recap": SwitchInfo("memory", "Short recaps of earlier stretches of play, older than the turn history.",
                        needs=("knowledge_base",)),
    "game_knowledge": SwitchInfo("memory", "What the player has learned in this game (ways out, what moves did, where "
                                           "items came from), kept by the harness.", needs=("ram_facts",)),
    "intent": SwitchInfo("memory", "One concrete step for one goal, shown every turn until the model says it is done "
                                   "or dropped.", needs=("knowledge_base",)),
    "claim_check": SwitchInfo("memory", "Under each 'blocked' or 'no exit' claim in the model's notes and goals, a "
                                        "line of what the game showed of that place.",
                              needs=("knowledge_base", "ram_facts")),
    "person_check": SwitchInfo("memory", "Under a goal or note naming a person the game named, where and when the player "
                                         "last talked to them, if after the note was written.",
                               needs=("knowledge_base", "ram_facts")),
    "clues": SwitchInfo("memory", "At something blocking the way, up to two earlier texts the player saw that "
                                  "share its rare words in capitals.", needs=("dialog_text", "action_feedback")),
    "claim_test": SwitchInfo("acts", "After a stuck notice only: a 'blocked' claim becomes a closed choice whose "
                                     "reply item test walks to what the game has not shown there yet.",
                             needs=("claim_check", "pathfinder", "exploration_map", "loop_detection"), strong=True),
    "battle_record": SwitchInfo("memory", "In a wild battle while a goal is about catching: the tally of the player's "
                                          "own last wild battles fought while catching, and its last catch. "
                                          "On by default when its needs are on (not in baseline); a config "
                                          "that says false keeps it off.",
                                needs=("ram_facts", "knowledge_base")),
    "goal_tie": SwitchInfo("memory", "Beside the exploration target: one line tying the first goal to something "
                                     "reachable (a place and its exits by ways used, a person, sign, door or item "
                                     "ball and the steps to it; tall grass for a catch goal only once a text the "
                                     "player saw tied wild Pokémon to grass; a Pokémon Center for a healing goal "
                                     "only once the player has been in one).",
                           needs=("exploration_map", "knowledge_base", "ram_facts")),
    "journey": SwitchInfo("memory", "A go_to trip under way: on every free turn one line before the goals saying "
                                    "where the player was going and how to go on (since WP7.89 no area notice "
                                    "fires mid-trip in any run).",
                          needs=("pathfinder", "exploration_map")),
    # --- WP8.53 to WP8.55 ---
    "catch_facts": SwitchInfo("memory", "In a wild battle while a goal is about catching, at its start and at the "
                                        "action menu: the party's size, where the game said the last catch went, "
                                        "and the foe's species against the party, the catches seen and the "
                                        "species a goal names.", needs=("ram_facts", "knowledge_base")),
    "said_vs_pressed": SwitchInfo("memory", "When a turn's reasoning named one menu entry as its choice and the "
                                            "presses chose another, one line at the next menu of the same kind "
                                            "saying both.", needs=("action_feedback",)),
    "remedy_record": SwitchInfo("memory", "At a heal decision (a new healing goal, the first attempt that did "
                                          "nothing, a status under half HP): the last healing the player saw work "
                                          "and the last attempt that did nothing.", needs=("ram_facts",)),
    # --- end WP8.53 to WP8.55 ---
    "progress_record": SwitchInfo("memory", "Ground the player itself opened by pushing a boulder: the pushes that did "
                                            "it, where it is blocked again, and what is still open, with how earlier "
                                            "ones were lost.", needs=("ram_facts",)),   # WP8.60
    "obstacle_record": SwitchInfo("memory", "At an obstacle tried three times or more (a walk with no way, a message that "
                                            "put the player back): how often, from where, and whether anything the game "
                                            "keeps changed since the last try.", needs=("ram_facts",)),   # WP7.90
    "obstacle_contrast": SwitchInfo("memory", "With the obstacle record, once per visit: the ground the player itself "
                                              "opened in this region by pushing a boulder.",
                                    needs=("obstacle_record",)),   # WP7.90
    "matchup_record": SwitchInfo("memory", "At the battle's action menu and move list: for each move the active "
                                           "Pokémon may choose, in menu order, the effect messages the game showed "
                                           "after its earlier uses on this foe species, with the counts.",
                                 needs=("ram_facts", "dialog_text")),   # WP8.52
    "move_record": SwitchInfo("memory", "Where a move is learned or forgotten: the Pokémon's own record with each of "
                                        "its moves (uses, foes that fainted right after, when its PP last came back "
                                        "to full, how it was learned and whether a TM left the bag).",
                              needs=("ram_facts", "dialog_text")),   # WP7.91
}


def _needs_text(info: SwitchInfo) -> list[str]:
    out = []
    for need in info.needs:
        out.append(" or ".join(need) if isinstance(need, tuple) else need)
    if info.needs_setting:
        out.append(info.needs_setting)
    return out


def switch_rows() -> list[dict]:
    """One plain row per switch for the page, in ``HELP_SWITCHES`` order."""
    rows = []
    for name in HELP_SWITCHES:
        info = SWITCH_INFO[name]
        rows.append({
            "name": name,
            "group": info.group,
            "meaning": info.meaning,
            "needs": _needs_text(info),
            "needs_switches": [list(n) if isinstance(n, tuple) else [n] for n in info.needs],
            "conflicts": list(info.conflicts),
            "opt_in": name in OPT_IN_SWITCHES,
            "built": name not in NOT_IMPLEMENTED_SWITCHES,
            "strong": info.strong,
            "presets": [p for p, values in PRESETS.items() if values[name]],
        })
    return rows
