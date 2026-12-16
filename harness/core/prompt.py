"""Prompt assembly. This is the one place where help switches take effect.

``build_prompt`` returns the messages for the model, a plain-text rendering for
the turn log and the PNG bytes of the image that was sent. Each switch is
checked in this file and nowhere else; a part that a switch turns off is not
built at all, so nothing derived from it can leak into the text.

Parts, in order, from the least to the most often changing (so a runtime can
reuse its prompt cache)::

    system message
      1. Rules, then the adapter's game text         always; the "note" field
                                                     is offered only if notes is on
    user message
      2. ## Tips from the person running this game  present iff a tip is shown: prompt.tips (help.tips) and
                                                     the operator's, one per line, each only in its places;
                                                     the title follows prompt.tips_voice (WP8.29)
         ## Your character                          present iff character is on: the sheet the model
                                                     wrote, then CHARACTER_LINE; "(none) ..." without one
         ## Summary of earlier turns                 only when turn_summary is on and
                                                     a summary exists; otherwise absent
      3. ## Your notes                               present iff notes is on; "(none)" if empty
         ## What has happened in the game            iff event_log is on and the adapter has events
         ## What the game last asked of you          iff asked_line is on and something stands
         ## What you have learned in this game       iff game_knowledge is on and the adapter's text is
                                                     not empty (WP8.33)
         ## Where you are going                      iff journey is on (WP8.47) and the loop has a go_to trip
                                                     open and the player free to walk
         ## Goals set by the person running this game  only while the operator has pinned goals
         ## Your goals                               these three iff knowledge_base is on
         ## Your current step                        only with intent on (WP8.37) and a step to show, or the
                                                     one line that it ran out; right after the goals
         ## Side goals: things to look at when ...   (it replaces notes); each "(none)" if empty;
         ## What you did earlier                     only with recap on and a recap built (WP8.34): after the
                                                     goals and their lists, before the entries
         ## What you did here before                 only with progress_record on (WP8.60) and the adapter's
         ## Standing now because of what you did     text for it: after the goals and their lists, before
                                                     the recaps
         ## What you know that matches now           the side goals section only with side_goals on
         ## Things you guessed, not yet checked      only while a shown entry has basis "guess"
         ## Other things you know (names only)       with prompt.memory_names false: "## Other things you
                                                     know" and one line that counts them (WP8.38)
         ## Your notes on this place                 present iff place_notes is on; "(none)" if empty
                                                     Under claim_check (WP8.38) a goal, side goal, entry or
                                                     note holding a negative route claim has one line under
                                                     it: what the game showed of the place it is about
      4. ## Recent turns, oldest first               always; "(none)" before turn 1. One line per turn;
                                                     under dialog_text a line carries the text that
                                                     went by in that turn (cut, or "the same as turn N").
                                                     While the observation has an episode label the
                                                     list reaches back to the episode's start
      5. ## Facts                                    present iff ram_facts is on
         ## Map of the screen                        present iff tile_grid is on; "(none)" if the
                                                     adapter has no map for this screen
         ## Explored so far                          present iff exploration_map is on; "(none)" if
                                                     the adapter has nothing to show
         ## Text shown during your last action       only when dialog_text is on and some text
                                                     appeared and went by while acting; otherwise absent
         ## Dialog                                   present iff dialog_text is on; "(none)" if no text
      6. ## Current screenshot + the image           present iff screenshot is on
         ## Result of your last action               present iff action_feedback is on; "(none)" on turn 1.
                                                     A notice about the model's memory writes (a
                                                     refusal, a cut) is added to its end
         ## Tried before here                        only with obstacle_record on (WP7.90) and the adapter's
                                                     text for it (with obstacle_contrast, its sentence after)
         ## About your memory                        only when knowledge_base is on, action_feedback
                                                     is off and there is such a notice (with only
                                                     commentary on it is titled "About your last answer")
         ## Notice                                   only when loop_detection is on and a nudge is passed
                                                     (the area notice gets the adapter's "not tried yet"
                                                     text added when exploration_map is on)
         ## Change made by a human                   only when the operator changed the goals or ran a
                                                     command since the last prompt (``operator_note``)
         ## Hint from a human                        only when a hint is passed

The rule for an empty section: a section that a switch controls is either
absent (switch off) or present with the marker ``(none)`` (switch on, nothing
to show). Only the summary, the text seen while acting, the memory notice, the
nudge and the hint are absent when empty, because they appear rarely.

With ``pathfinder`` on (opt-in) the rules explain the ``{"walk_to": [x, y]}``
and ``{"go_to": "name"}`` items under "actions" in a few plain sentences (no
place, no way: the adapter finds it), add an example that walks up to someone
and presses A and one that goes back to an invented place, and say a walk counts
as one press. A history line names a walk as "walk to (x,y)" or 'go to "name"',
never the presses it made. With ``exploration_map`` on too, the explored area
ends with one line saying that any place named there can be gone to with
``go_to`` and any tile with ``walk_to``. With ``loop_detection`` on too, the
notice carries the walk reminder on a turn the loop passes ``blocked_turns``.
With the switch off nothing changes.

With ``explore_action`` on (opt-in, WP7.33) nothing changes in the rules: the action is named only in
the Notice section, by one sentence (``explore_offer_text``), on the turns the loop offers it
(``explore_offer``: the turns it is still offered after this one), never otherwise. It describes the
action only: what it does and for how long it is offered, never where to go.

With ``naming`` on (opt-in, WP7.40) the actions field explains the ``{"type": "NAME"}`` item (typed on
the naming screen and confirmed for the model; an empty name keeps the game's own) and one rule, in the
generic words (no game's things named), says that a name the game asks for is the model's to choose. Nothing else changes.

With ``menu_choice`` on (opt-in, WP7.29) the rules explain the ``{"choose": "NAME"}`` item the
same way (the menu on screen, the cursor moved and A pressed for the model, chained picks each
from the menu on screen when they run, B still backs out), add an example that picks from an
invented shop's menu, and say a choose counts as one press. How a menu is shown is the adapter's
(its dialog text lists the entries); a history line names a choice as 'choose "NAME"'.

Side goals: on a turn whose last action showed text (``seen_text`` not empty) and
with the list not empty, the side-goals section ends with one line asking the model
to send the list again without an entry that action finished.

Two switches also change the rules text. With ``screenshot`` off the rules say
the model gets a text description of the game instead of a picture. With
``auto_advance_text`` on they add one sentence saying that text which only
waits for a button is continued automatically (and, when ``dialog_text`` is
on, shown on the next turn). The adapter does the continuing; the loop passes
the switch to ``Adapter.act`` and this module only words the rules.

Knowledge base (``knowledge_base``). The goals are always shown. The entries
shown in full are chosen by ``memory.match_entries`` against a context made
ONLY of text this same prompt shows (``knowledge_context``): the facts
(``ram_facts``), the map (``tile_grid``), the dialog and the text seen while
acting (``dialog_text``) and the feedback line (``action_feedback``). So the
choice can never reveal something a switch hides. With no words to match on,
the most recently changed entries are shown instead. Entries are added in rank
order while the goals and entries fit ``prompt.knowledge_shown_tokens``;
entries the model named in its last ``recall`` are always shown, after the
ranked ones. Every other entry is listed by name, all of them, so the model
knows what it has. The rules then explain ``goals``, ``remember`` and
``recall`` (``note`` is not offered: the two switches cannot both be on).

``build_reflection_prompt`` builds the separate reflection call (switch
``reflection``): rules for a reply without actions, the reason for the pause,
what happened since the last reflection (``reflection_transcript_tokens``,
the newest turns kept), the facts and dialog under their switches, then the
goals and entries (``reflection_knowledge_tokens``; all of them if they fit).
No image. The reason names the adapter's label (such as "a battle ended") and
says a milestone was reached only when ``ram_facts`` is on.

``mode``, ``facts`` and ``progress`` of the ``Observation`` are never read
here, and ``location`` only to pick the notes on this place (``place_notes``). The facts block is the adapter's ``facts_text`` and nothing
else (under ``battle_record``, the adapter's ``battle_record`` block, which is that text with the record of wild
battles fought while catching in it: WP8.45); the map is the adapter's ``map_text`` and the explored area its
``explored_text``, each shown as it is. ``novelty`` is for the stuck detector
and never read here. Note stamps
carry a location, which comes from RAM: with ``ram_facts`` off the stamp is shown as ``[turn 12]`` with no place. The notes file and the
cap are unaffected, so the stored notes do not depend on the switch.

Commentary (``commentary``). The reply format gains an optional ``comment``,
listed first, with one example that shows it. The comment is for people watching: since WP4.10 it is
not shown back to the model (a small model quoted its own comment as evidence and kept a false belief
alive for 17 turns). With ``prompt.comments_in_history`` (off by default) a turn's line in the recent
turns gains the comment the model made then, and the field's description says so. The
wording is generic on purpose: it hints at nothing in any game and does not ask
the model to forget what it knows. A notice about a comment that was cut or
dropped rides on the feedback line like the knowledge-base notices.

Character (``character``, needs ``commentary`` and ``knowledge_base``; WP8.21). The section "Your character"
(``character_section``) comes right after the tips, before everything else in the user message: it changes
only when a reflection rewrites it, so it belongs to the part a runtime's prompt cache keeps, and it is the
frame the rest of the prompt is read in. It holds the sheet as the model wrote it (``KnowledgeBase.character``)
and ``CHARACTER_LINE``: traits and tastes are leanings that may tip a choice and never rule one out; the voice
belongs in the comment and the reasoning stays plain, and the Voice line's example is a manner, not a line to
say again (WP8.22: Haiku pasted its example back word for word). With no sheet (the call before the first turn
failed) it reads ``CHARACTER_NONE``. The rules describe ``comment`` in the character's voice
(``_FIELD_COMMENT_CHARACTER``): until WP8.22 required on every turn; since WP8.23 a rule, not a permission (the
user's persona guide: a small model ignores "may" and follows "does X when Y"): a comment only on a turn when
one of the listed moments just happened (someone or something new, a place to go into or a thing to look at,
a conversation ended, a battle turn, a battle won or lost, a change of plan, being stuck) or the result line
asks for one, and on every other turn none; and never a copy of an earlier one. Only the examples that show
such a moment carry a comment (``_EXAMPLE_COMMENTS_LATER``: the talk in the blue house and walking up to the
man by the fence); the first example, plain walking, carries none under the switch: with a comment in nearly
every example, Haiku and Gemma 26B commented on 50 of 50 turns. The model's own comments are shown in its
recent turns as 'You said: "..."' (``config.comments_in_history``: ``[character] comments_in_history``, true
by default; 'Your comment' before WP8.23, after which Haiku sent its previous comment again word for word 5
times in 50 turns), and "What you said here
before" (``said_here_section``), right after "Your character" and only under ``ram_facts``, lists up to
``[character] said_here`` earlier comments made in the current place (``Observation.location``) that the
recent turns do not show, newest first, with how long ago and, since WP8.66, the actions that comment's reply
asked for ("(then you asked RUN)"), which ran right after it. Since WP8.66 the comment is listed after "actions"
(in the field list, the schema and every example), so the line is written once the actions are chosen, and the
field asks it to carry on from what was said before and to say so in character when the play turns from it (a
vow, a plan, a grudge); the character colours the words, never the choice. ``commentary`` alone keeps the
comment first. The reflection shows the same section, its rules offer ``character`` (the whole
new sheet) and its task ends with one line asking whether what happened changes the character
(``REFLECTION_TASK_CHARACTER``, or ``REFLECTION_TASK_NO_CHARACTER`` while there is none). With the switch off
nothing of this is built.

Side goals (``side_goals``, needs ``knowledge_base``). A second short list the model keeps apart
from its goals: things to look at when it is near them. The rules describe the ``side_goals``
reply field (and the learning example shows one), the section "Side goals: things to look at when
you are near them" follows the goals ("(none)" when empty), and the reflection shows and may set
them too. With the switch off nothing of this is built, so a prompt is byte for byte what it was
before the switch existed, whatever the knowledge base holds.

Goals set aside (``knowledge_base``, no switch of its own). When the model's own write leaves a goal
out of its goals, the knowledge base keeps it on a list of at most eight. The section "Goals you set
aside" follows the goals (and the side goals) and is built only while the list is not empty: one
line per goal with the turn it was set aside, then one line saying that putting a goal back in the
goals takes it up again. The ``goals`` field's description says a goal left out is kept there. The
reflection shows the same section and may send ``set_aside`` to replace the list.

Pinned goals (``knowledge_base``, no switch of its own). Goals only the operator sets (operator kind
``pinned``). The section "Goals set by the person running this game" comes before "Your goals" and is
built only while the list is not empty; no reply of the model changes it. The reflection shows it too.

Basis and guesses (``knowledge_base``). A ``remember`` item may carry ``basis`` (saw, told, guess);
the field is explained in the rules and the learning example uses it. The entries chosen to be shown
that have basis ``guess`` are listed apart, under "Things you guessed, not yet checked", each with the
turn it was last written; that section is absent while none is shown. The memory guide says what wins
over memory: the Facts under ``ram_facts``, otherwise the screen. The reflection shows the same
section and its task asks which guesses were confirmed or shown wrong. ``shown_every_turn`` is the text
a write is checked against for restating (the facts, under ``ram_facts`` only).

Where an entry was written (``knowledge_base``). Each entry carries the location label of the turn that
wrote it (``Entry.place``); under ``ram_facts`` the entries shown in full, the guesses and the reflection's
list end with ``(written in <place>, turn N)`` (a guess without a place keeps ``(written on turn N)``), and the
memory guide says that coordinates start again in every place, so a coordinate written down should carry
the place's name (a goal's, and with ``side_goals`` a side goal's, too). With ``ram_facts`` off none of
this is shown, as with the location of notes.

History lines also cover turns in which nothing was pressed because no reply could be used (shown under
``action_feedback``, worded by ``reply.skipped_turn_text``), and, with ``prompt.comments_in_history``, a
comment that repeats the previous turn's is replaced by "(the same comment as turn N)".

Place notes (``place_notes``, needs ``knowledge_base`` and ``ram_facts``). The rules explain the
``place_note`` field with an example; "Your notes on this place" lists the notes on
``Observation.location`` (the one place this module reads it, which is why the switch needs
``ram_facts``), numbered, with the turn of each. The reflection also offers ``drop_place_notes``.
With the switch off nothing of this is built.

The reflection's task asks what was learned that will still be true 100 turns from now.

Goal upkeep (``knowledge_base``, no switch of its own; WP8.16, WP4.10). Each goal and side goal carries a
``GoalStamp`` (the turn and place of the write that first brought its text in, kept through rewordings,
and ``about``, the place its text points at when the adapter could tell). Under ``ram_facts`` a goal line
ends, after two spaces, with ``[in <about>; written turn N]`` when ``about`` is known, else ``[written turn
N, while in <place>]``. Until WP4.10 it read ``(written in <place>, turn N)``, right after the goal: a
small model took it for the place the goal was about, and copied it back into its goals, where it was
tagged again (``memory.strip_goal_tags`` now takes every such tag off what a reply sends, and the goals
field says the bracketed part is added). Once a goal is ``prompt.goal_stale_turns`` old or more (0, the
default, never) the tag adds ``, M turns ago, still not done?``, and that tail is shown without
``ram_facts`` too, as ``[written turn N, ...]`` (a turn count is not read from RAM; the place is). A goal
set aside is listed with ``[set aside on turn N]``. The rules offer ``done``: goals taken off for good, not set aside.
After a turn that showed text or took the player to another place (``build_prompt``'s ``place_changed``)
the goals end with ``GOALS_DONE_LINE`` (and the side goals with their line). With the area notice
(``area_notice``) and goals to show, ``AREA_GOALS_LINE`` follows the notice. The reflection shows every
goal's age (``turn``) and its task asks of each goal whether it is finished, still wanted or no longer
makes sense. Pinned goals have no stamp and are never asked about.

Area notice. ``build_prompt``'s ``untried`` (``Observation.untried_text`` on a turn where the stuck
detector's area notice fires) is added to the end of the notice under ``exploration_map``; the
reflection that notice can start gets it in its reason under the same switch (and the whole area
reason only under ``loop_detection``).

Escalation (``loop_detection``; WP4.9, second version WP4.10). On a turn where the stuck detector
escalates (notices ignored, ``harness.core.stuck.Escalation``), ``build_prompt``'s ``escalation`` replaces
the nudge in the Notice section with ``escalation_text``, a mirror and then a question about the action:
how many notices in how many turns (and, from the second escalation of a series on, which time this
is); what the model repeated and what it produced (``mirror_text``: the one or two (action list,
situation) pairs sent most often, how many times, the result line each time under ``action_feedback``,
and whether those turns met anything new), or, when nothing was sent twice from the same situation with
the same result, the counts of WP4.9 (turns that ended in the same few situations, the places, under
``ram_facts`` by name, and the action lists repeated most); from the second escalation of a series on,
under ``knowledge_base``, the ``next`` the model wrote after the previous one beside what it sent since
(``plan_text``), or ``ESCALATION_NO_NEXT`` when it wrote none; then under ``knowledge_base`` each goal with
its age (where it was written is in the goals section of the same prompt) and ``ESCALATION_QUESTION_GOALS``:
keep a goal that still matters, say in ``next`` what you will do differently and what you expect to see,
``done`` only for a goal that is finished or mistaken. Until WP4.10 the question was "Which of these
goals is finished or wrong?", and a model with a goal that was neither kept it and walked back through
the same door. ``untried`` follows under ``exploration_map`` as on an area-notice turn; ``AREA_GOALS_LINE``
is not added. The reflection an escalation starts (``ReflectionReason.escalation``) leads with the same
facts, shows the turns of the stretch with repeating runs folded (``_folded_transcript``), lists each goal
with its age, and asks in order: what was repeated and what happened each time, is the goal followed
still worth it (``done`` if not), what will be done differently and what is expected (``next``), goals
only if they change.

``next`` (``knowledge_base``; WP4.10). The rules offer the field when ``loop_detection`` is on too (the
notice is what asks for it). The model's latest ``next`` (``KnowledgeBase.next_plan``) is shown at the end
of the goals section, labelled with its turn (``NEXT_LINE``), in the ``prompt.next_turns`` prompts after
the turn it was written on. The harness never judges the plan; it only places it beside what was done.

Goal review (``goal_review``, needs ``reflection``; WP8.17). With a goal or side goal to review, the
reflection's goals and side goals become one section, "Your goals: give each one a verdict"
(``REVIEW_TITLE``): under ``loop_detection`` a line saying how long ago something new was met, then per
goal a block ``Goal 1: <text>  <tag>`` (side goals ``Side goal A: ...``: a number and a letter, so that a
small model cannot mix the two lists up), the ``goal_check`` note, how many reviews it was kept through and
since when, the plan written when it was last kept at the limit, and, when it is at the limit (kept through
``prompt.goal_review_keeps`` reviews in a row with no progress between them), a line saying a keep needs a
new plan in its item's ``next``; "no milestone" is said under ``ram_facts`` and "little new met" under
``loop_detection``. The task asks for a verdict on every goal (``_review_task``, naming those at the limit)
after the usual question about what was learned, or after the escalation's questions. The rules describe
``review`` and ``goals`` / ``side_goals`` that only add, drop ``done`` and show examples with a review.
``review_retry_text`` is the follow-up asking for the goals left without a usable verdict. With
``prompt.goal_review_limit`` ``drop`` the limit line, the task and the rules say that a goal at the limit
cannot be kept (``done`` or ``drop``, else it is set aside for the model); ``forced_aside_text`` is the
sentence of the next turn after the harness set one aside, and the set-aside list marks such a goal
``[set aside on turn N at the review limit]`` with ``SET_ASIDE_FORCED_HINT``. With the switch
off, or nothing to review, nothing of this is built and the prompt is byte for byte what it was.

Standard library plus Pillow.
"""
from __future__ import annotations

import base64
import io
import json
import re
from dataclasses import dataclass, replace
from functools import lru_cache
from typing import Any, Callable, Mapping, Sequence

from PIL import Image

from harness.core.config import Config, HelpConfig, comments_in_history
from harness.core.interfaces import MAX_PRESSES_PER_TURN, WALKS, Button, GoTo, Observation, Press, WalkTo
from harness.core.memory import (
    GOAL,
    MAX_GOALS,
    MAX_SET_ASIDE,
    MAX_SIDE_GOALS,
    Entry,
    GoalStamp,
    History,
    HistoryEntry,
    KnowledgeBase,
    NextPlan,
    Notes,
    Parked,
    SIDE,
    SaidComment,
    SetAside,
    TranscriptTurn,
    clean_line,
    cut_text,
    estimate_tokens,
    match_entries,
    match_words,
    name_key,
    same_words,
    strip_goal_tags,
)
from harness.core.character import CHARACTER_TITLE
from harness.core.intent import STEP_TITLE
from harness.core.journey import JOURNEY_TITLE
from harness.core.claims import ClaimChecker
from harness.core.recap import RECAP_TITLE
from harness.core.monologue import RULE_WHEN_MOMENTS, rule_when
from harness.core.reply import MAX_REMEMBER, action_text, skipped_turn_text
from harness.core.stuck import Escalation, Repeat
from harness.core.tips import Tip, tips_shown, tips_title

__all__ = [
    "Prompt",
    "ReflectionReason",
    "build_prompt",
    "character_section",
    "GoalReviewContext",
    "build_reflection_prompt",
    "escalation_text",
    "knowledge_context",
    "mirror_text",
    "reflection_rules_text",
    "review_retry_text",
    "forced_aside_text",
    "rules_text",
    "select_knowledge",
    "shown_every_turn",
    "upscale_png",
    "NONE_MARKER",
]

NONE_MARKER = "(none)"

#: The goals section while the model holds no goal (and the operator pinned none): a model that sent its
#: last goal in "done" was shown a bare "(none)" and went on with no goal (Gemma 12B, Nov 29, 2026).
NO_GOALS_LINE = '(none) You have no goal now: send "goals" with what you are trying to do next.'


# --------------------------------------------------------------------------
# Rules (part 1)
# --------------------------------------------------------------------------

_RULES_HEAD = """\
You are playing a video game through an emulator. Play the game and make progress through it.

Each turn you see the game and you answer with button presses.
The buttons are A, B, UP, DOWN, LEFT, RIGHT, START and SELECT.

Answer with one JSON object and nothing else. It has these fields:
- "reasoning": one or two short sentences about what you see and what to do.
- "actions": a list of presses. Each item has "button" and may have "count", the number of times to press it. The default count is 1."""

# The comment field (commentary). Listed before "reasoning", so the model writes it first.
_FIELD_COMMENT = """
- "comment": optional. Your own commentary for people watching you play: what you notice, what you make of it, how it is going. Good moments: a place, person, creature or thing you have not met before, a surprise, or being stuck or repeating yourself. One or two sentences, in your own voice. Your recent comments are listed with your recent turns, so you do not repeat yourself. Leave it out when you have nothing new to say."""

# The comment field under the character switch (WP8.21), in the character's voice. Since WP8.66 it is listed after
# "actions" (and in every example comes after the actions list), so the line is written once the actions are chosen
# and fits them: a model that wrote "I must avenge it!" first could still choose RUN in the same reply (the user's
# example of Dec 14, 2026). The rule asks the line to carry on from what was said before and to say so in character
# when the play changes course; the character colours the words, never the choice. Optional since WP8.22 (the
# user's wish of Dec 3, 2026: a line after every step was too much). WP8.23: "optional ... when something is worth
# it" was a permission, and Haiku and Gemma 26B both commented on 50 of 50 turns; by the user's persona guide a
# model follows "does X when Y", so the field is a rule: the moments, the result line's ask, and none otherwise.
# Generic: it names no game's things.
_FIELD_COMMENT_CHARACTER = """
- "comment": one or two sentences in your character's voice, for the people watching, written after "reasoning" and "actions": it is how your character sees what you do in this answer. Write a comment only on a turn when one of these has just happened: you met someone or found something new; you came to a place you want to go into or a thing you want to look at; a conversation ended (say what you make of what was said); a battle turn played out; a battle was won or lost; you changed your plan (say why); you are stuck. Write one too when the result of your last action asks for a comment. On every other turn leave "comment" out: walking on, moving through a menu or reading on is no reason for one. A comment is never a copy of an earlier one: say something you have not said before. It fits what you do in this answer and carries on from what you said before: when you now do something other than what you said you would (a vow, a plan, a grudge), say so in your character's voice ("...but not like this. I need to rest first."), never as if the earlier line was not said. Your character colours your words; it never makes you choose a worse action. Your earlier comments are shown in your recent turns after "You said"."""

# The sentence of _FIELD_COMMENT that holds only with prompt.comments_in_history.
_COMMENTS_LISTED = " Your recent comments are listed with your recent turns, so you do not repeat yourself."
# ...and of _FIELD_COMMENT_CHARACTER.
_COMMENTS_LISTED_CHARACTER = ' Your earlier comments are shown in your recent turns after "You said".'

_EXAMPLE_COMMENT = '"comment": "A bakery I have not seen before, and the door is open. I wonder what they sell.", '

_RULES_NOTE_FIELD = """
- "note": optional. A short text to remember. You will see your notes on later turns."""

_RULES_EXAMPLE = """

Example of a valid answer:
{"reasoning": "The way ahead is open, so I walk up and then press A.", "actions": [{"button": "UP", "count": 3}, {"button": "A"}]}"""

_RULES_EXAMPLE_WITH_NOTE = """

Example of a valid answer:
{"reasoning": "The way ahead is open, so I walk up and then press A.", "actions": [{"button": "UP", "count": 3}, {"button": "A"}], "note": "The door on the left did not open."}"""

# The goals, remember and recall fields (knowledge_base). The second example
# is invented and generic on purpose: it must not hint at any real game.
_FIELD_GOALS = f"""
- "goals": optional. Your goals, most important first, at most {MAX_GOALS}. Send it only when your goals change. It replaces the whole list. A goal you leave out of the list is kept in a list of goals set aside, so nothing is lost. Put a finished goal in "done" instead. The part in square brackets after a goal is added for you; do not write it."""

# The done field (knowledge_base): goals taken off for good. Two wordings, with and without side goals.
_FIELD_DONE = """
- "done": optional. Goals that are finished or no longer make sense, written as in your list. They are taken off for good, not set aside."""

_FIELD_DONE_SIDE = """
- "done": optional. Goals or side goals that are finished or no longer make sense, written as in your lists. They are taken off for good, not set aside."""

_FIELD_SIDE_GOALS = f"""
- "side_goals": optional. A second list, apart from your goals: things to look at when you are near them, such as a door you have not tried, a person you have not talked to, or something odd. At most {MAX_SIDE_GOALS}. They do not replace your goals: keep working on your goals and look at these on the way. Take an entry off once you have looked at it. Send it only when it changes. It replaces the whole list."""

# The next field (knowledge_base with loop_detection): what the model will do differently.
_FIELD_NEXT = """
- "next": optional. When you are asked for it: what you will do differently now, and what you expect to see, in one sentence. It is shown to you on your next turns."""

# The step field (intent, WP8.37). Generic: it names no game's things.
_FIELD_STEP = """
- "step": optional. The one step you are taking now toward a goal, kept and shown to you every turn until you end it: {"goal": 1, "do": "what you are doing now", "until": "what you will see when it is done", "status": "new"}. A battle, a menu, text or a new place does not end it. Send it when you start a step, and again with "status": "done", "blocked" or "drop" when it ends."""

# The step in the learning example (intent): right after its goals.
_EXAMPLE_GOALS = '"goals": ["Come back to the bakery in the morning"], '
_EXAMPLE_STEP = '"step": {"goal": 1, "do": "Wait at the inn until morning", "until": "it is light outside", "status": "new"}, '

_FIELD_SET_ASIDE = f"""
- "set_aside": optional. Goals that an earlier answer left out of your goals are kept, so nothing is lost, and shown under "Goals you set aside". Send "set_aside" to take off the ones that are finished or no longer make sense. At most {MAX_SET_ASIDE}. It replaces the whole list."""

_FIELD_REMEMBER = """
- "remember": optional. A list of things to keep in your memory, each {"name": "...", "text": "..."}. Writing a name you already have replaces it. An empty text deletes it.
  An item may also have "basis": "saw" when you saw it happen, "told" when a person or a sign said it, or "guess" when it is your own idea that you have not checked. Guesses are shown apart until you write them again as "saw" or "told"."""

_FIELD_RECALL = """
- "recall": optional. A list of names from your memory. Those entries are shown to you in full on your next turn."""

# The place_note field (place_notes). Generic: it names no place and no kind of place.
_FIELD_PLACE_NOTE = """
- "place_note": optional. One lasting thing you learned about the place you are in, in one sentence, such as where a way out leads or what a person there said. It is added to your notes on this place, which you see whenever you are there."""

_FIELD_DROP_PLACE_NOTES = """
- "drop_place_notes": optional. The numbers of notes under "Your notes on this place" that turned out to be wrong. They are deleted."""

_RULES_KNOWLEDGE_EXAMPLE = """

Example of an answer on a turn where you learned something:
{"reasoning": "The woman in the blue house said the bakery opens in the morning, so I leave for now.", "actions": [{"button": "DOWN", "count": 2}], "goals": ["Come back to the bakery in the morning"], "remember": [{"name": "bakery", "text": "It was closed when I came. The woman in the blue house said it opens in the morning.", "basis": "told"}]}"""

_RULES_KNOWLEDGE_EXAMPLE_SIDE = """

Example of an answer on a turn where you learned something:
{"reasoning": "The woman in the blue house said the bakery opens in the morning, so I leave for now. There was a door I did not try.", "actions": [{"button": "DOWN", "count": 2}], "goals": ["Come back to the bakery in the morning"], "side_goals": ["Try the green door next to the bakery"], "remember": [{"name": "bakery", "text": "It was closed when I came. The woman in the blue house said it opens in the morning.", "basis": "told"}]}"""

_RULES_PLACE_NOTE_EXAMPLE = """

Example of an answer that keeps a note on the place you are in:
{"reasoning": "The stairs at the back only lead to a locked room, so I go back out.", "actions": [{"button": "DOWN", "count": 3}], "place_note": "The stairs at the back lead to a locked room and nothing else."}"""

# The memory guide, shared by the turn rules and the reflection rules.
_GUIDE_HEAD = """

About your memory:
- What you learn is kept only if you write it with "remember"."""

_GUIDE_SHOWN = """
- Each turn you see your goals, the entries that match what is happening now, and the names of your other entries. Use "recall" to see any of them in full."""

_GUIDE_BODY_HEAD = """
- Worth keeping: things that stay true. How the game works, what worked and what did not, creatures, places, people, and things to do later.
- Not worth keeping: where you are right now or what you are about to do. You see that every turn anyway.
- Write what you saw happen or were told. If you write a guess, give it the basis "guess". If an entry turns out to be wrong, write it again with the right text, or delete it."""

_GUIDE_FACTS = """
- If your memory disagrees with the Facts, the Facts are right: correct the entry."""

_GUIDE_SCREEN = """
- If your memory disagrees with what is on the screen, the screen is right: correct the entry."""

_GUIDE_PLACE = """
- Something about the place you are in goes in "place_note". Use "remember" for what holds wherever you are."""

_GUIDE_COORDINATES = """
- Coordinates start again in every place. A coordinate in your memory or in a goal means nothing without the place, so write the name of the place with it."""
_GUIDE_COORDINATES_SIDE = _GUIDE_COORDINATES.replace("in a goal", "in a goal or side goal", 1)

_GUIDE_BODY_END = f"""
- Keep each entry to a sentence or two, under a short name that says what it is about. At most {MAX_REMEMBER} entries in one answer."""


def _guide_body(facts: bool, place_notes: bool, side_goals: bool = False) -> list[str]:
    """The memory guide's body: the facts line says what wins over memory (the Facts under
    ``ram_facts``, else the screen); the line that coordinates start again in every place only under
    ``ram_facts`` too (the position and the place's name are shown there; it names side goals with
    ``side_goals``); the place line only with ``place_notes``."""
    coordinates = _GUIDE_COORDINATES_SIDE if side_goals else _GUIDE_COORDINATES
    return [_GUIDE_BODY_HEAD, _GUIDE_FACTS if facts else _GUIDE_SCREEN, *([coordinates] if facts else []),
            *([_GUIDE_PLACE] if place_notes else []), _GUIDE_BODY_END]

_GUIDE_TURN_END = """
- Most turns need no "remember" and no "goals" at all."""

_RULES_TAIL_LIST = f"""

Rules for the actions:
- Use at most {MAX_PRESSES_PER_TURN} presses in total in one answer. A count of 3 is 3 presses. If you send more, the actions that would go past {MAX_PRESSES_PER_TURN} are left out.
- The presses are sent one after another.
- The sequence stops early when something changes. For example, you walk into a wall, a battle starts, a new area loads or the text on the screen changes.
- When you are not sure, send fewer presses."""

# The walk_to item (pathfinder). It names no place and gives no way: the harness finds it.
_FIELD_WALK = """
  An item can also be {"walk_to": [x, y]}: you walk by yourself to the tile at x, y of the place you are in, in the same coordinates as your position. If someone or something is on that tile (a person, a sign, a wall), you stop next to it, facing it. If it is a door, stairs or an exit mat, you go through it. The walk finds its own way over the whole place, also around things the screen does not show. The items after a walk run once you get there; if the walk is stopped or cannot get there, they are not run.
  An item can also be {"go_to": "name"}: you walk by yourself to a place you have been before, by its name, along ways you have already used. One go_to goes through at most one exit; the result says what is next, and you send the same go_to again to go on."""

_RULES_WALK_EXAMPLE = """

Example of an answer that walks up to someone and talks to them:
{"reasoning": "The man by the fence may know the way, so I walk up to him and talk to him.", "actions": [{"walk_to": [12, 7]}, {"button": "A"}]}

Example of an answer that goes back to a place you have been:
{"reasoning": "I need to rest, and I have been to the inn before, so I go back there.", "actions": [{"go_to": "Inn"}]}"""

# The choose item (menu_choice). Generic: it names no menu of any game.
_FIELD_CHOOSE = """
  An item can also be {"choose": "NAME"}: you pick the entry NAME of the menu on the screen, written as the menu lists it. The cursor is moved there and A is pressed for you. Several can follow one another: each picks from the menu on the screen when it runs, so a choose can pick from a menu the one before it opened. A yes/no question is always shown to you first: when a choice brings one up, the actions after it are not run, and you answer it yourself. The same happens when a choice leads to text, to a screen that is not a list of entries, or to another place. If the menu has no such entry, nothing is pressed and you are told the entries there are. B still backs out of a menu, and the buttons still work as before."""

# The type item (naming, WP7.40). It says what the item does, never which name to give.
_FIELD_TYPE = """
  An item can also be {"type": "NAME"}: on a screen where a name is typed, NAME is typed for you and confirmed, and you are told the name that was given. {"type": ""} confirms with nothing typed, which keeps the name the game gives then. If the screen cannot take NAME (a letter its keyboard does not have, or more letters than it allows), nothing is pressed and you are told what it allows. It counts as one press."""

# The turn item (turn_action, WP7.82): one sentence. Generic: it says what the press does, not what it is good for here.
_FIELD_TURN = """
  An item can also be {"turn": "DOWN"} (or UP, LEFT, RIGHT): you turn to face that way without taking a step, so that an A after it acts on the next tile that way even when you could walk onto it."""

_RULES_CHOOSE_EXAMPLE = """

Example of an answer that picks from a menu:
{"reasoning": "The shop's menu is open and I need rope, so I pick Buy and then the rope.", "actions": [{"choose": "Buy"}, {"choose": "Rope"}]}"""

# One line after the explored area (pathfinder and exploration_map).
EXPLORED_WALK_LINE = ('You can walk by yourself to any place named here with {"go_to": "name"}, '
                      'and to any tile of this place with {"walk_to": [x, y]}.')
# The same line when the explored text names a place or part no way the player used reaches (WP8.58: Luna T40674
# read the plain line beside "Victory Road - 1F (north part: none; not reached by any way you have used)", sent
# go_to there and was refused). The plain line stays where nothing is so marked, so those prompts are unchanged.
EXPLORED_WALK_LINE_REACHED = ('You can walk by yourself with {"go_to": "name"} to any place named here that a way '
                              'you have used reaches, and with {"walk_to": [x, y]} to any tile of this place a walk '
                              'reaches.')
_UNREACHED = ("no way you have used reaches", "not reached by any way you have used")
"""How the explored text marks a place or part no used way reaches (the adapter's words)."""

# The reminder after being blocked often (pathfinder, shown under loop_detection).
WALK_REMINDER = ('You were blocked on {n} of your last {of} turns. A walk finds the way around by itself: '
                 '{{"walk_to": [x, y]}} for a tile, {{"go_to": "name"}} for a place you know.')

# The explore action (explore_action, WP7.33), said only on a turn it is offered, at the end of the
# Notice section. It says what the action does and for how long it is offered; never where to go.
EXPLORE_OFFER = ('Offered now: the action {{"explore": true}}. It walks you by yourself toward something '
                 'you have not explored yet (a way out not used, a part not seen, or ground not walked), '
                 'through at most one exit, and the result says where it went. You may send it {when}; once '
                 'it has walked, it is not offered again until another notice.')
# Added by the loop to the feedback of an explore sent on a turn it was not offered.
EXPLORE_UNAVAILABLE_TEXT = ("The explore action is offered only for a few turns after a notice about being "
                            "stuck, so nothing was done for it.")

# The side goals after a turn that showed text or changed place (side_goals).
SIDE_GOALS_DONE_LINE = 'If your last action finished one of these, send "side_goals" again without it.'

# The goals after a turn that showed text or changed place (knowledge_base).
GOALS_DONE_LINE = 'If your last action finished one of these, send it in "done".'

# Added to the area notice while there are goals (knowledge_base and loop_detection).
AREA_GOALS_LINE = 'Is a goal you have been following already finished, or does it make no sense? Then send it in "done".'

# The escalated notice (loop_detection; see escalation_text). The question is about the action, not the goal.
ESCALATION_QUESTION_GOALS = ('Keep a goal that still matters. What will you do differently now, and what do you expect '
                             'to see? Answer in "next". If a goal is finished or mistaken, send it in "done".')
ESCALATION_QUESTION_NEXT = 'What will you do differently now, and what do you expect to see? Answer in "next".'
ESCALATION_QUESTION = "What will you do differently now, and what do you expect to see?"
ESCALATION_NO_NEXT = 'You did not answer the last notice with "next".'

# The model's latest next, at the end of the goals section (knowledge_base; prompt.next_turns prompts).
NEXT_LINE = 'What you said you would do differently (turn {turn}): "{text}"'


def _ordinal(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def _times(n: int) -> str:
    return "once" if n == 1 else ("twice" if n == 2 else f"{n} times")


def _and_list(items: Sequence[str]) -> str:
    items = list(items)
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def _more(n: int) -> str:
    return "once more" if n == 1 else ("twice more" if n == 2 else f"{n} more times")


def _quoted(text: str) -> str:
    """Text for inside quotes: one line, no final full stop (the sentence around it has one)."""
    return clean_line(text).rstrip(" .")


def mirror_text(escalation: Escalation, results: bool = True, places: bool = True) -> str:
    """What the model repeated and what it produced (``Escalation.repeats``), in plain words; empty when
    nothing was repeated. ``results`` is the ``action_feedback`` switch: the result line is quoted only
    where the model is shown result lines. The novelty sentence counts the turns those actions led to
    that had a novelty set."""
    reps: Sequence[Repeat] = escalation.repeats
    if not reps:
        return ""
    out: list[str] = []
    for i, r in enumerate(reps):
        spot = "another spot" if i and r.actions == reps[0].actions else "the same spot"
        spot += _elsewhere(r, escalation.place) if places else ""
        head = f'You sent "{_quoted(r.actions)}" from {spot} {_times(len(r.turns))}'
        out.append(head + (f" in the last {escalation.turns} turns." if i == 0 else "."))
        if results and r.result:
            lead = ("Each time the result was" if i == 0 else "Each time") + ("" if r.exact else " much the same")
            out.append(f'{lead}: "{_quoted(r.result)}".')
    known = sum(r.known for r in reps)
    met = sum(r.met_new for r in reps)
    if known:
        out.append("Those turns met nothing new." if met == 0 else f"{met} of those {known} turns met something new.")
    return " ".join(out)


def _elsewhere(repeat: Repeat, here: str | None) -> str:
    """" in <place>" when the repeat was sent from a place other than ``here`` (WP7.93), else nothing. The
    labels are read from RAM, so the callers pass them only under ``ram_facts``."""
    if repeat is None or repeat.place is None or here is None or repeat.place == here:
        return ""
    return f" in {repeat.place}"


def plan_text(plan: NextPlan, repeats: Sequence[Repeat], here: str | None = None) -> str:
    """The model's ``next`` from after the previous escalation, quoted beside what it sent since: the pair
    of ``repeats`` sent most often from ``plan.start`` on (nothing more when none was)."""
    text = f'After the last notice you said you would: "{_quoted(plan.text)}".'
    best, since = None, 0
    for r in repeats:
        n = sum(1 for t in r.turns if t >= plan.start)
        if n > since:
            best, since = r, n
    if best is not None:
        text += f' Since then you sent "{_quoted(best.actions)}" from the same spot{_elsewhere(best, here)} {_more(since)}.'
    return text


def escalation_facts(
    escalation: Escalation, show_place: bool, *, results: bool = True, plan: NextPlan | None = None,
    plan_missing: bool = False,
) -> str:
    """The facts of an escalation in plain words: the notices, then the mirror (``mirror_text``; quoting
    results only with ``results``, the ``action_feedback`` switch) or, when it is empty, the situations,
    the places (named only with ``show_place``, the ``ram_facts`` switch: the labels are read from RAM)
    and the actions repeated most; then ``plan`` beside what was done since (``plan_text``) or
    ``ESCALATION_NO_NEXT`` when ``plan_missing``. No advice and no question."""
    e = escalation
    s = "" if e.notices == 1 else "s"
    parts = [f"You were given {e.notices} notice{s} in the last {e.span} turns and went on the same way."]
    if e.number > 1:
        parts.append(f"This is the {_ordinal(e.number)} time you are told this.")
    mirror = mirror_text(e, results, show_place)
    if mirror:
        parts.append(mirror)
    else:
        parts += _stretch_counts(e, show_place)
    if plan is not None:
        parts.append(plan_text(plan, e.repeats, e.place if show_place else None))
    elif plan_missing:
        parts.append(ESCALATION_NO_NEXT)
    return " ".join(parts)


def _stretch_counts(e: Escalation, show_place: bool) -> list[str]:
    """The counts of WP4.9, for an escalation without a mirror."""
    parts: list[str] = []
    if e.same_turns:
        where = "the same situation" if e.situations == 1 else f"one of the same {e.situations} situations"
        parts.append(f"{e.same_turns} of your last {e.turns} turns ended in {where}.")
    places = [clean_line(p) for p in e.places if clean_line(p)]
    if len(places) == 1:
        parts.append(f"All of them were in {places[0]}." if show_place else "All of them were in the same place.")
    elif 2 <= len(places) <= 3 and e.place_changes >= 2:
        line = f"You went back and forth between the same {len(places)} places {_times(e.place_changes)}"
        parts.append(f"{line}: {_and_list(places)}." if show_place else f"{line}.")
    elif places and e.place_changes:
        parts.append(f"You were in {len(places)} places and changed place {_times(e.place_changes)}.")
    if e.actions:
        parts.append("Actions you repeated most: " + ", ".join(f"{clean_line(a)} ({n} times)" for a, n in e.actions) + ".")
    return parts


def escalation_text(
    config: Config,
    escalation: Escalation,
    knowledge: KnowledgeBase | None,
    turn: int | None = None,
    plan: NextPlan | None = None,
    plan_missing: bool = False,
) -> str:
    """The escalated notice (see the module docstring): ``escalation_facts``, then under
    ``knowledge_base`` the goals with their ages ("written 25 turns ago", from the ``turn`` of the prompt), then the
    question. ``plan`` (the ``next`` written after the previous escalation of the series) and
    ``plan_missing`` (none was written) are said only under ``knowledge_base``, where ``next`` exists."""
    switches = config.help
    kb = switches.knowledge_base and knowledge is not None
    text = escalation_facts(escalation, switches.ram_facts, results=switches.action_feedback,
                            plan=plan if kb else None, plan_missing=plan_missing and kb)
    if not kb:
        return f"{text} {ESCALATION_QUESTION}"
    goals = list(knowledge.goals)
    if not goals:
        return f"{text} {ESCALATION_QUESTION_NEXT}"
    lines = [text, "Your goals:"]
    for i, g in enumerate(goals, start=1):
        stamp = knowledge.goal_stamp(g)
        # the age only: where each was written is in the goals section of the same prompt
        age = f"  [written {_turns_ago(turn - stamp.turn)}]" if stamp is not None and turn is not None else ""
        lines.append(f"{i}. {clean_line(g)}{age}")
    lines.append(ESCALATION_QUESTION_GOALS)
    return "\n".join(lines)

_RULES_PRESS_COUNT = "A count of 3 is 3 presses."
_RULES_PRESS_COUNT_WALK = "A count of 3 is 3 presses, and a walk is 1."
_RULES_PRESS_COUNT_CHOOSE = "A count of 3 is 3 presses, and a choose is 1."
_RULES_PRESS_COUNT_BOTH = "A count of 3 is 3 presses, and a walk or a choose is 1."

# The walk_around switch: a blocked run of direction presses is walked around.
_RULES_WALK_AROUND = """
- When the direction presses at the start of your answer are blocked on the way, you are walked around what is in the way to the tile they would have ended on, if you can stand there and the way round is short. Then the rest of your answer runs."""

_RULES_AUTO_ADVANCE = """
- Text that only waits for a button is continued automatically, so you never need to press A just to read on."""

_RULES_AUTO_ADVANCE_SHOWN = """
- Text that only waits for a button is continued automatically and shown to you on your next turn, so you never need to press A just to read on."""

# The naming switch (WP7.40): one rule. Generic (rule 1: the core names no game's things): the user's
# sentence named one game's creatures and rival; the orchestrator's generic wording replaced it.
_RULES_NAMING = """
- When the game asks you to name something (yourself, a rival, a creature), the name is yours to choose: send {"type": "NAME"} on the naming screen."""

_RULES_TAIL_END = """

Your memory of this game may be wrong. Trust what you observe."""

# With the screenshot switch off the model gets text only; the first rules
# paragraph must not promise a picture.
_RULES_HEAD_PICTURE = "Each turn you see the game and you answer with button presses."
_RULES_HEAD_TEXT = "Each turn you get a text description of the game and you answer with button presses."


def rules_text(
    notes_enabled: bool,
    adapter_text: str = "",
    *,
    screenshot: bool = True,
    auto_advance_text: bool = False,
    dialog_text: bool = True,
    knowledge: bool = False,
    commentary: bool = False,
    side_goals: bool = False,
    pathfinder: bool = False,
    facts: bool = False,
    place_notes: bool = False,
    walk_around: bool = False,
    comments_shown: bool = False,
    next_field: bool = False,
    menu_choice: bool = False,
    character: bool = False,
    naming: bool = False,
    intent: bool = False,
    turn_action: bool = False,
    monologue: str = "moments",
) -> str:
    """The system message: the fixed rules, then the adapter's game text.

    ``monologue`` (``[character] monologue``, with ``character``): the sentences of the comment rule that say when to
    comment name that level's moments (``harness.core.monologue.rule_when``); ``moments`` keeps the rule as it was.

    With ``intent`` (and ``knowledge``; WP8.37) the ``step`` field is explained after ``next`` and the
    learning example sets a step.

    With ``character`` (and ``commentary``) the ``comment`` field is the character's, in its voice, at the
    moments worth one (``_FIELD_COMMENT_CHARACTER``), and the later examples carry their own comments. It is
    listed after the ``actions`` field and its items, and in the examples it follows the actions list (WP8.66),
    so the line is written once the actions are chosen; ``commentary`` alone keeps it first.

    With ``menu_choice`` the actions field explains the ``choose`` item (and that B still backs out
    of a menu), an example picks from a menu, and the press limit says a choose counts as one.

    With ``naming`` (WP7.40) the actions field explains the ``type`` item and one generic rule says that
    a name the game asks for is the model's to choose. With ``turn_action`` (WP7.82) the actions field
    explains the ``turn`` item in one sentence.

    ``comments_shown`` (``prompt.comments_in_history``) keeps the sentence of the ``comment`` field that
    says recent comments are listed with the recent turns. ``next_field`` (``loop_detection``, with
    ``knowledge``) explains the ``next`` field.

    With ``knowledge``, ``facts`` (the ``ram_facts`` switch) decides whether the memory guide says
    the Facts or the screen win over memory, and ``place_notes`` (the ``place_notes`` switch) adds
    the ``place_note`` field, an example that uses it and one guide line.

    What varies with the help switches: the ``note`` field (offered when
    ``notes_enabled``), the wording about what the model sees (a picture, or a
    text description when ``screenshot`` is false) and one sentence about
    automatic text continuing (when ``auto_advance_text`` is true; it says the
    text is shown on the next turn only if ``dialog_text`` is true). With
    ``knowledge`` (the ``knowledge_base`` switch) the ``goals``, ``remember``
    and ``recall`` fields are explained, a second example shows a turn where
    something was learned, and a short guide says what is worth keeping.
    With ``commentary`` the ``comment`` field is listed first and the first
    example carries one. With ``side_goals`` (and ``knowledge``) the ``side_goals`` field is
    explained after ``goals`` and the learning example shows one. With ``pathfinder`` the
    actions field explains the ``walk_to`` item, an example walks up to someone and talks,
    and the press limit says a walk counts as one. With ``walk_around`` (which needs the pathfinder)
    one rule says that blocked direction presses at the start of an answer are walked around.
    """
    head = _RULES_HEAD if screenshot else _RULES_HEAD.replace(_RULES_HEAD_PICTURE, _RULES_HEAD_TEXT)
    field = ""
    if commentary:
        field = _FIELD_COMMENT_CHARACTER if character else _FIELD_COMMENT
        if character and monologue != "moments":   # the level's own moments (the user's decision of Dec 15, 2026)
            field = field.replace(RULE_WHEN_MOMENTS, rule_when(monologue), 1)
        listed = _COMMENTS_LISTED_CHARACTER if character else _COMMENTS_LISTED
        field = field if comments_shown else field.replace(listed, "", 1)
        if not character:   # written first, before "reasoning" (WP8.4); under character after "actions" (WP8.66)
            head = head.replace('\n- "reasoning"', field + '\n- "reasoning"', 1)
    parts = [head]
    if pathfinder:
        parts.append(_FIELD_WALK)
    if menu_choice:
        parts.append(_FIELD_CHOOSE)
    if naming:
        parts.append(_FIELD_TYPE)
    if turn_action:
        parts.append(_FIELD_TURN)
    if commentary and character:
        parts.append(field)
    if notes_enabled:
        parts.append(_RULES_NOTE_FIELD)
    side_goals = side_goals and knowledge
    place_notes = place_notes and knowledge
    if knowledge:
        parts.append(_FIELD_GOALS)
        if side_goals:
            parts.append(_FIELD_SIDE_GOALS)
        parts.append(_FIELD_DONE_SIDE if side_goals else _FIELD_DONE)
        if next_field:
            parts.append(_FIELD_NEXT)
        if intent:
            parts.append(_FIELD_STEP)
        parts += [_FIELD_REMEMBER, _FIELD_RECALL]
        if place_notes:
            parts.append(_FIELD_PLACE_NOTE)
    example = _RULES_EXAMPLE_WITH_NOTE if notes_enabled else _RULES_EXAMPLE
    if commentary and not character:   # under character plain walking is no moment for a comment (WP8.23)
        example = example.replace('{"reasoning"', "{" + _EXAMPLE_COMMENT + '"reasoning"', 1)
    parts.append(example)
    intent = intent and knowledge
    if knowledge:
        learned = _RULES_KNOWLEDGE_EXAMPLE_SIDE if side_goals else _RULES_KNOWLEDGE_EXAMPLE
        if intent:
            learned = learned.replace(_EXAMPLE_GOALS, _EXAMPLE_GOALS + _EXAMPLE_STEP, 1)
        parts.append(learned)
        if place_notes:
            parts.append(_RULES_PLACE_NOTE_EXAMPLE)
    if pathfinder:
        parts.append(_RULES_WALK_EXAMPLE)
    if menu_choice:
        parts.append(_RULES_CHOOSE_EXAMPLE)
    count = (_RULES_PRESS_COUNT_BOTH if pathfinder and menu_choice else _RULES_PRESS_COUNT_WALK if pathfinder
             else _RULES_PRESS_COUNT_CHOOSE if menu_choice else _RULES_PRESS_COUNT)
    parts.append(_RULES_TAIL_LIST.replace(_RULES_PRESS_COUNT, count, 1))
    if pathfinder and walk_around:
        parts.append(_RULES_WALK_AROUND)
    if auto_advance_text:
        parts.append(_RULES_AUTO_ADVANCE_SHOWN if dialog_text else _RULES_AUTO_ADVANCE)
    if naming:
        parts.append(_RULES_NAMING)
    if knowledge:
        parts += [_GUIDE_HEAD, _GUIDE_SHOWN, *_guide_body(facts, place_notes, side_goals), _GUIDE_TURN_END]
    parts.append(_RULES_TAIL_END)
    text = "".join(parts)
    if commentary and character:   # the later examples carry comments of their own (WP8.22), after the actions (WP8.66)
        for start, comment in _EXAMPLE_COMMENTS_LATER:
            text = _comment_after_actions(text, '\n{"reasoning": "' + start, comment)
    game = adapter_text.strip()
    if game:
        text += "\n\n" + game
    return text


def _comment_after_actions(text: str, start: str, comment: str) -> str:
    """``text`` with ``"comment": comment`` put right after the ``actions`` list of the first example line that
    begins with ``start`` (WP8.66: under ``character`` the comment is written once the actions are chosen).
    Unchanged when there is no such line."""
    i = text.find(start)
    if i < 0:
        return text
    j = text.find('"actions": [', i)
    end = text.find("\n", i + 1)
    if j < 0 or (end >= 0 and j > end):
        return text
    depth, k, in_string = 0, j + len('"actions": '), False
    while k < len(text):
        ch = text[k]
        if in_string:
            if ch == "\\":
                k += 1
            elif ch == '"':
                in_string = False
        elif ch == '"':
            in_string = True
        elif ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth == 0:
                return text[:k + 1] + ', "comment": "' + comment + '"' + text[k + 1:]
        k += 1
    return text


# Under the character switch: the comments of the examples, by the start of each example's reasoning, each fitting
# what that example does. Until WP8.22 every later example carried the same "I like this place more and more.",
# which taught repeating; until WP8.23 every example but two carried one, which taught "always" (Haiku and Gemma 26B
# commented on 50 of 50 turns). Now only the examples that show a moment the comment field lists carry one: a
# conversation that ended (the woman in the blue house) and someone new (the man by the fence). The first example
# (walking up and pressing A), the stairs, the walk to the inn and the menu pick carry none. Invented and generic,
# like the examples: no game is named.
_EXAMPLE_COMMENTS_LATER: tuple[tuple[str, str], ...] = (
    ("The woman in the blue house", "Closed! The smell from that bakery was the best thing in town, so I will be back at dawn."),
    ("The man by the fence", "That man has been leaning on the same fence post all day. He must know this place."),
)


_REFLECTION_HEAD = """\
You are playing a video game through an emulator. The game is paused now and you press no buttons. This is a moment to look back at what happened and update your goals and your memory.

Answer with one JSON object and nothing else. It has these fields:
- "reasoning": one or two short sentences about what you learned."""

_REFLECTION_EXAMPLES = """

Example of a valid answer:
{"reasoning": "I learned when the bakery opens, so I plan to come back.", "goals": ["Come back to the bakery in the morning"], "remember": [{"name": "bakery", "text": "It was closed when I came. The woman in the blue house said it opens in the morning.", "basis": "told"}]}

Example of a valid answer when nothing new happened:
{"reasoning": "Nothing happened that I did not know already.", "remember": []}"""


# Goal review (goal_review, WP8.17): the reflection answers for every goal. The examples are invented
# and generic, like the others; they hint at nothing in any game.
_FIELD_REVIEW = """
- "review": your verdict on every goal you hold, one item each, like {"goal": 1, "verdict": "keep", "because": "..."}. "goal" is the number shown before the goal. "verdict" is one of:
  "done": it is finished. It is taken off.
  "drop": it is wrong, or not worth it now. It goes to "Goals you set aside".
  "keep": you are still working on it. "because" is then required: one sentence on what you saw that says it is still worth it.
  A goal marked "At the limit" is kept only if its item also has "next": what you will do differently for it, not the plan you wrote for it last time."""

_LIMIT_RULE_PLAN = ('A goal marked "At the limit" is kept only if its item also has "next": what you will do '
                    'differently for it, not the plan you wrote for it last time.')
_LIMIT_RULE_DROP = ('A goal marked "At the limit" cannot be kept: answer "done" or "drop" for it. One that is kept '
                    'anyway, or gets no verdict, is set aside for you.')

_FIELD_REVIEW_SIDE = _FIELD_REVIEW.replace(
    'every goal you hold', 'every goal and side goal you hold', 1).replace(
    '"goal" is the number shown before the goal.',
    '"goal" is the label shown before it: the number of a goal ({"goal": 1, ...}), or the letter of a side goal, '
    'in quotes ({"goal": "A", ...}).', 1)

_FIELD_GOALS_REVIEW = f"""
- "goals": optional. New goals to add, most important first. Write only goals you do not have yet: the goals you hold stay or go as your "review" says. At most {MAX_GOALS} goals in all. The part in square brackets after a goal is added for you; do not write it."""

_FIELD_SIDE_GOALS_REVIEW = f"""
- "side_goals": optional. New side goals to add: things to look at when you are near them, apart from your goals. Write only ones you do not have yet: the side goals you hold stay or go as your "review" says. At most {MAX_SIDE_GOALS} in all."""

_REFLECTION_EXAMPLES_REVIEW = """

Example of a valid answer:
{"reasoning": "The bakery was closed, and the woman in the blue house said it opens in the morning.", "review": [{"goal": 1, "verdict": "keep", "because": "The woman said the bakery opens in the morning, so I can still buy the bread there.", "next": "Wait by the bakery until morning instead of knocking again."}, {"goal": 2, "verdict": "done", "because": "I found the lost key under the bench."}], "goals": ["Bring the key to the guard at the gate"], "remember": [{"name": "bakery", "text": "It was closed when I came. The woman in the blue house said it opens in the morning.", "basis": "told"}]}

Example of a valid answer when nothing new happened:
{"reasoning": "Nothing happened that I did not know already.", "review": [{"goal": 1, "verdict": "keep", "because": "The door I am heading for is still ahead of me."}], "remember": []}"""

_REFLECTION_EXAMPLES_REVIEW_SIDE = _REFLECTION_EXAMPLES_REVIEW.replace(
    '{"goal": 2, "verdict": "done", "because": "I found the lost key under the bench."}',
    '{"goal": 2, "verdict": "done", "because": "I found the lost key under the bench."}, '
    '{"goal": "A", "verdict": "drop", "because": "The green door is only painted on the wall."}', 1)


def reflection_rules_text(
    adapter_text: str = "", *, side_goals: bool = False, facts: bool = False, place_notes: bool = False,
    next_field: bool = False, review: bool = False, limit_mode: str = "plan", character: bool = False,
    intent: bool = False,
) -> str:
    """The system message of the reflection call. It depends on no switch but ``side_goals``,
    ``ram_facts`` (``facts``: what the guide says wins over memory), ``place_notes`` (the
    ``place_note`` and ``drop_place_notes`` fields), ``loop_detection`` (``next_field``: the ``next``
    field, which the escalation's reflection asks for) and ``goal_review`` (``review``: the ``review``
    field, ``goals`` and ``side_goals`` that only add, no ``done``, examples with a review): the reply
    has no actions and the memory works the same at any help level."""
    if review:
        fields = ([_FIELD_REVIEW_SIDE, _FIELD_GOALS_REVIEW, _FIELD_SIDE_GOALS_REVIEW] if side_goals
                  else [_FIELD_REVIEW, _FIELD_GOALS_REVIEW])
        if limit_mode == "drop":   # prompt.goal_review_limit: at the limit only done or drop
            fields[0] = fields[0].replace(_LIMIT_RULE_PLAN, _LIMIT_RULE_DROP, 1)
    else:
        fields = (
            [_FIELD_GOALS, _FIELD_SIDE_GOALS, _FIELD_DONE_SIDE] if side_goals else [_FIELD_GOALS, _FIELD_DONE]
        )
    if next_field:
        fields.append(_FIELD_NEXT)
    if intent:   # WP8.37: a reflection may set or end the step too
        fields.append(_FIELD_STEP)
    fields += [_FIELD_SET_ASIDE, _FIELD_REMEMBER]
    if place_notes:
        fields += [_FIELD_PLACE_NOTE, _FIELD_DROP_PLACE_NOTES]
    if character:   # help.character (WP8.21): the one place the sheet can be rewritten
        fields.append(_FIELD_CHARACTER)
    examples = _REFLECTION_EXAMPLES
    if review:
        examples = _REFLECTION_EXAMPLES_REVIEW_SIDE if side_goals else _REFLECTION_EXAMPLES_REVIEW
    parts = [_REFLECTION_HEAD, *fields, examples, _GUIDE_HEAD, *_guide_body(facts, place_notes, side_goals),
             _RULES_TAIL_END]
    text = "".join(parts)
    game = adapter_text.strip()
    if game:
        text += "\n\n" + game
    return text


# --------------------------------------------------------------------------
# Image
# --------------------------------------------------------------------------


def upscale_png(image: Image.Image, factor: int) -> bytes:
    """Upscale by an integer factor with nearest-neighbour and encode as PNG."""
    rgb = image.convert("RGB")
    if factor != 1:
        rgb = rgb.resize((rgb.width * factor, rgb.height * factor), Image.NEAREST)
    buf = io.BytesIO()
    rgb.save(buf, format="PNG")
    return buf.getvalue()


def _png_size(png: bytes) -> tuple[int, int]:
    with Image.open(io.BytesIO(png)) as im:
        return im.size


# --------------------------------------------------------------------------
# History lines
# --------------------------------------------------------------------------


def _press_text(press: Press | WalkTo | GoTo) -> str:
    return action_text(press)


def _requested_text(entry: HistoryEntry) -> str:
    return ", ".join(_press_text(p) for p in entry.requested) or "nothing"


def _executed_text(executed: tuple[Button | WalkTo | GoTo, ...]) -> str:
    """Runs of the same button merged (``UP x3``); a walk is listed as the walk (``walk to
    (36,20)``, ``go to "Mart"``), never as the presses it made."""
    runs: list[Press | WalkTo | GoTo] = []
    for button in executed:
        if isinstance(button, WALKS):
            runs.append(button)
        elif runs and isinstance(runs[-1], Press) and runs[-1].button == button:
            runs[-1] = Press(button, runs[-1].count + 1)
        else:
            runs.append(Press(button, 1))
    return ", ".join(_press_text(p) for p in runs) or "nothing"


def _asked(requested: Sequence[Press | WalkTo | GoTo]) -> tuple[Button | WalkTo | GoTo, ...]:
    """The requested actions as ``executed`` would list them if all of them ran."""
    return tuple(b for p in requested for b in ([p] if isinstance(p, WALKS) else [p.button] * p.count))


def _flat_text(boxes: Sequence[str]) -> str:
    """Text boxes on one line: each box flattened, the boxes joined with " / "."""
    return " / ".join(c for c in (clean_line(b) for b in boxes) if c)


def _cut_visibly(text: str, cap_tokens: int) -> str:
    room = cap_tokens * 4
    return text if len(text) <= room else text[:room].rstrip() + "\u2026 (cut)"


COMMENT_LABEL = "Your comment"
"""How a turn's comment is introduced in the recent turns (``prompt.comments_in_history``)."""

SAID_LABEL = "You said"
"""...under ``help.character`` (WP8.23): a comment is something already said, not a field to fill again. As
"Your comment: ..." at the end of the last line, Haiku sent the previous turn's comment again word for word on
5 of 50 turns (Dec 3, 2026)."""


THOUGHT_LABEL = "you thought"
"""How a turn's reasoning is introduced in the recent turns (``prompt.reasoning_turns``, WP8.30): the model's
own past words, before what it asked. On Dec 6, 2026 Qwen 4 35B walked north to catch Pokémon on an operator's
hint and, the hint gone, walked back south for its Gym goal: the recent turns showed what it did there, never
why."""


def _history_line(
    entry: HistoryEntry,
    with_feedback: bool,
    with_comment: bool = False,
    text_part: str = "",
    label: str = COMMENT_LABEL,
    thought: str = "",
) -> str:
    """One history line: what was asked, what ran, the result, then (when
    ``text_part`` is given) the text that went by, then the model's own comment after ``label``.
    The comment goes last because it is the model's reaction to what came before it. ``thought`` (the
    turn's reasoning, already cut) goes first, as what the model thought before it asked."""
    line = _history_line_core(entry, with_feedback, thought)
    if text_part:
        line += " " + text_part
    comment = clean_line(entry.comment or "") if with_comment else ""
    if comment and entry.comment_repeat is not None:
        same = "the same comment" if label == COMMENT_LABEL else "the same"
        return f"{line} {label}: ({same} as turn {entry.comment_repeat})"
    return f'{line} {label}: "{comment}"' if comment else line


def _history_lines(
    entries: Sequence[HistoryEntry], switches: HelpConfig, text_tokens: int, comments: bool = False,
    reasoning_turns: int = 0, reasoning_tokens: int = 60,
) -> list[str]:
    """The lines of the "Recent turns" section. Under ``dialog_text`` each carries
    the text seen in that turn, cut to ``text_tokens``; a text equal to that of an
    earlier listed turn is replaced by a pointer to it. ``comments`` (``commentary`` with
    ``config.comments_in_history``) adds the model's own comment to its turn's line, after
    ``SAID_LABEL`` under ``help.character``, else ``COMMENT_LABEL``. The newest ``reasoning_turns``
    lines whose turn played a reply with a reasoning (not skipped, not a human's) start with it, cut
    visibly past ``reasoning_tokens`` (``THOUGHT_LABEL``)."""
    label = SAID_LABEL if getattr(switches, "character", False) else COMMENT_LABEL
    thinking = [e.turn for e in entries
                if e.skipped is None and not e.by_operator and clean_line(e.reasoning or "")]
    with_thought = set(thinking[-reasoning_turns:]) if reasoning_turns > 0 else set()
    lines: list[str] = []
    first_seen: dict[str, int] = {}
    for entry in entries:
        if entry.skipped is not None:  # nothing was pressed: no game result to show, only why
            if switches.action_feedback:
                lines.append(f"Turn {entry.turn}: {skipped_turn_text(entry.skipped, history=True)}")
            continue
        part = ""
        if switches.dialog_text:
            flat = _flat_text(entry.seen_text)
            if flat:
                if flat in first_seen:
                    part = f"Text: the same as turn {first_seen[flat]}."
                else:
                    first_seen[flat] = entry.turn
                    part = f'Text: "{_cut_visibly(flat, text_tokens)}"'
        thought = (_cut_visibly(clean_line(entry.reasoning or ""), reasoning_tokens)
                   if entry.turn in with_thought else "")
        lines.append(_history_line(entry, switches.action_feedback, comments, part, label, thought))
    return lines


def _history_line_core(entry: HistoryEntry, with_feedback: bool, thought: str = "") -> str:
    if entry.by_operator:  # a manual turn: a human pressed the buttons, the model chose nothing
        line = f"Turn {entry.turn}: a human took the controls and pressed {_executed_text(entry.executed)} (not your choice)."
        feedback = clean_line(entry.feedback) if with_feedback else ""
        return f"{line} Result: {feedback}" if feedback else line
    opener = f'{THOUGHT_LABEL} "{thought}" and asked ' if thought else "asked "
    if not with_feedback:
        return f"Turn {entry.turn}: {opener if thought else ''}{_requested_text(entry)}"
    asked = _asked(entry.requested)
    if entry.stop_event is None and entry.executed == asked:
        ran = "Ran all of it."
    elif entry.stop_event is None:
        ran = f"Ran {_executed_text(entry.executed)}."
    else:
        ran = f"Ran {_executed_text(entry.executed)}, stopped early ({clean_line(entry.stop_event)})."
    line = f"Turn {entry.turn}: {opener}{_requested_text(entry)}. {ran}"
    feedback = clean_line(entry.feedback)
    if feedback:
        line += f" Result: {feedback}"
    return line


# --------------------------------------------------------------------------
# Knowledge base
# --------------------------------------------------------------------------


def knowledge_context(
    switches: HelpConfig,
    observation: Observation,
    feedback: str | None,
    seen_text: Sequence[str] = (),
) -> str:
    """The text entries are matched against: only what this prompt shows,
    each part under the switch that shows it."""
    parts: list[str] = []
    if switches.ram_facts:
        parts.append(observation.facts_text or "")
    if switches.tile_grid:
        parts.append(observation.map_text or "")
    if switches.dialog_text:
        parts += [t for t in seen_text if t]
        parts.append(observation.dialog_text or "")
    if switches.action_feedback:
        parts.append(feedback or "")
    return "\n".join(p for p in parts if p)


def _stamp(entry: Entry, show_place: bool) -> str:
    """The note after an entry that says where and when it was written, e.g. ``(written in Route 2 gate,
    turn 1467)``. Only with ``show_place`` (the ``ram_facts`` switch: the place is read from RAM) and when
    the entry has a place; a guess shows the turn either way."""
    if show_place and entry.place:
        return f" (written in {entry.place}, turn {entry.changed})"
    return f" (written on turn {entry.changed})" if entry.basis == "guess" else ""


def _entry_line(entry: Entry, show_place: bool) -> str:
    return entry.render() + _stamp(entry, show_place)


def _entry_cost(entry: Entry, show_place: bool = False) -> int:
    """Estimated tokens of an entry's line, counting the place stamp only where it is shown."""
    return estimate_tokens(entry.render() + (_stamp(entry, True) if show_place and entry.place else "") + "\n")


def _goal_lines(goals: Sequence[str]) -> list[str]:
    return [f"{i}. {g}" for i, g in enumerate(goals, start=1)]


def _turns_ago(n: int) -> str:
    return "just now" if n <= 0 else ("1 turn ago" if n == 1 else f"{n} turns ago")


PARKED_MIN = 2
"""A goal's line and the list of goals set aside say how often it was set aside from this many times on."""


def goal_stamp_text(
    stamp: GoalStamp | None, show_place: bool, now: int | None = None, stale_turns: int = 0, age: bool = False,
    parked: Parked | None = None,
) -> str:
    """The tag after a goal that says what it is about and when it was written, in square brackets after
    two spaces, so that it looks like a column the harness adds and not like goal text (until WP4.10 it
    was in round brackets right after the goal, and a small model copied it into the goals it sent back,
    again and again; the rules now say the bracketed part is added). ``show_place`` is the ``ram_facts``
    switch (the places are read from RAM): with the place the goal's text points at (``GoalStamp.about``)
    it is ``  [in Pallet Town; written turn 34]``, else with the place it was written in
    ``  [written turn 34, while in Pallet Town - Rival's House]``, worded so that it does not read as the
    goal's own place. Without ``show_place``, or without a place, the tag is shown only when it has more
    to say, as ``  [written turn 34, ...]``. ``now`` is the turn of the prompt: with ``age`` (the
    reflection) the tag adds how long ago (``  [in Pallet Town; written turn 34, 25 turns ago]``), and
    once the goal is ``stale_turns`` old or more (0: never) it adds that and asks
    (``, 116 turns ago, still not done?``). A goal set aside twice or more before ends ``; set aside 9 times
    before, first on turn 30661`` (``parked``, WP7.87). Empty without a stamp. ``memory.strip_goal_tags`` strips every
    form this has ever had from a goal a reply sends back."""
    if stamp is None:
        return ""
    ago = None if now is None else now - stamp.turn
    stale = stale_turns > 0 and ago is not None and ago >= stale_turns
    tail = ""
    if ago is not None and (age or stale):
        tail = ", " + _turns_ago(ago) + (", still not done?" if stale else "")
    if parked is not None and parked.times >= PARKED_MIN:
        tail += f"; set aside {parked.times} times before, first on turn {parked.first}"
    if show_place and stamp.about:
        return f"  [in {stamp.about}; written turn {stamp.turn}{tail}]"
    if show_place and stamp.place:
        return f"  [written turn {stamp.turn}, while in {stamp.place}{tail}]"
    return f"  [written turn {stamp.turn}{tail}]" if tail else ""


def _stamped_goal_lines(
    knowledge: KnowledgeBase, show_place: bool, now: int | None, stale_turns: int, age: bool = False,
    notes: Mapping[str, str] | None = None, claims: ClaimChecker | None = None,
) -> list[str]:
    """The goals, numbered, each with its stamp (``goal_stamp_text``) and, with ``notes``
    (``help.goal_check``), the adapter's sentence about its coordinates on a line of its own; with ``claims``
    (WP8.38) the claim's line under a goal that holds a negative route claim."""
    lines = []
    for i, g in enumerate(knowledge.goals, start=1):
        stamp = knowledge.goal_stamp(g)
        claim = _claim_note(claims, "goal", g, g, f"goal {i}", written=stamp.place if stamp else None,
                            turn=stamp.turn if stamp else None, about=stamp.about if stamp else None)
        lines.append(f"{i}. {g}{goal_stamp_text(stamp, show_place, now, stale_turns, age, knowledge.parked(g))}{_goal_note(notes, g)}{claim}")
    return lines


def _goal_note(notes: Mapping[str, str] | None, goal: str) -> str:
    """The line under a goal that says what is at its coordinates now (``Adapter.spot_of``), indented
    and in round brackets so that it reads as added by the harness; empty without one."""
    note = (notes or {}).get(goal)
    note = " ".join(note.split()) if isinstance(note, str) else ""
    return f"\n     ({note})" if note else ""


def _claim_note(claims: ClaimChecker | None, where: str, key: str, text: str, ref: str, *,
                written: str | None = None, turn: int | None = None, about: str | None = None,
                indent: str = "     ") -> str:
    """The line under a text the prompt shows when it holds a negative route claim (``harness.core.claims``,
    WP8.38): the claim is found and logged whenever ``claims`` is given; the line, indented as a goal's note,
    only while ``claims.show`` (``claim_check``). Empty otherwise."""
    if claims is None:
        return ""
    line = claims.line_for(claims.check(where, key, text, written, turn, about), ref)
    person = claims.person_line(where, text, turn)     # WP7.74: a person named and talked to since
    return "".join(f"\n{indent}{x}" for x in (line, person) if x)


MEMORY_NAMES_COUNT = ('{n} other {things} you wrote {are} kept but not listed here; "recall" with a name still '
                      'shows one in full.')
"""The body of "Other things you know" under ``prompt.memory_names`` false (WP8.38)."""


TIPS_TITLE = tips_title()
"""The section of ``prompt.tips`` (``help.tips``, WP5.5) and the operator's tips (WP8.29): first in the user
message, since it seldom changes (a runtime's prompt cache keeps it), and just before the pinned goals, events
and goals it may bear on. In the reflection it comes right before the events and the goals. This is the title
of the default voice; ``prompt.tips_voice`` chooses another (``harness.core.tips.tips_title``)."""


def tips_section(config, tips: Sequence[Tip] | None = None, location: str | None = None) -> list[tuple[str, str]]:
    """``[("tips", section)]`` with tips to show, else ``[]``. ``tips`` is the list to show (the loop's tip
    book: config and operator tips, already chosen for the place); None means the config's own tips under
    ``help.tips``, those scoped to places only where ``location`` is one of them. Each tip is on its own
    line as written; nothing is cut."""
    if tips is None:
        tips = tips_shown(config.prompt.tips, (), location, bool(config.help.tips))
    if not tips:
        return []
    title = tips_title(config.prompt.tips_voice)
    return [("tips", _section(title, "\n".join(f"- {t.text}" for t in tips)))]


ASKED_TITLE = "What the game last asked of you"
"""The section of ``Observation.asked_text`` (``help.asked_line``), right before the goals."""

EVENTS_TITLE = "What has happened in the game"
"""The section of ``Observation.events_text`` (``help.event_log``)."""

GAME_KNOWLEDGE_TITLE = "What you have learned in this game"
"""The section of the adapter's ``game_knowledge`` text (``help.game_knowledge``, WP8.33), after the events
and the asked line, before the goals."""


def game_knowledge_section(config: Config, text: str | None) -> list[tuple[str, str]]:
    """The section "What you have learned in this game" for ``text`` (the adapter's ``game_knowledge``, which the
    loop asks for on every turn), only under ``game_knowledge`` with ``ram_facts``; nothing otherwise."""
    switches = config.help
    if not (getattr(switches, "game_knowledge", False) and switches.ram_facts and (text or "").strip()):
        return []
    return [("game_knowledge", _section(GAME_KNOWLEDGE_TITLE, text.strip("\n")))]

CHARACTER_LINE = ('This is you while you play. When something your sheet names happens, your comment does what the '
                  'sheet says you do. Your traits tip a choice only between options that are otherwise close, and '
                  'never rule one out. Speak as this character in "comment"; keep "reasoning" plain. Your Voice line '
                  'shows how you speak: its example is not a line to say again, so put your comments in words of your '
                  'own, and never open two comments in a row with the same word.')
"""The sentence under the sheet in "Your character" (``help.character``)."""

CHARACTER_NONE = '(none) You have no character sheet yet: speak in your own voice in "comment".'
""""Your character" while the model has no sheet (the call before the first turn did not give one)."""

_FIELD_CHARACTER = """
- "character": optional. Your whole character sheet, rewritten, when what happened gives your character a reason to change: a loss that made you more careful, a new friend in your team, a place or a person you came to like or dislike. Keep its parts, one a line, and about its length. Leave it out when nothing changes it."""

REFLECTION_TASK_CHARACTER = ('\nYour character: did anything that happened change who you are? If it did, send the whole '
                             'new sheet in "character"; most of the time, leave it out.')
REFLECTION_TASK_NO_CHARACTER = ('\nYou have no character sheet yet: send one in "character", a few short lines '
                                '(Who, Disposition, Moves, Pressure, Voice).')


SAID_HERE_TITLE = "What you said here before"
"""The section of the model's earlier comments in the current place (``help.character``, WP8.22)."""

SAID_HERE_LINE = ("These are your own words from earlier times in this place, newest first. Stay consistent with "
                  "them, or if you see it differently now, say what changed your mind.")
"""The sentence that opens "What you said here before"."""


def said_here(config, knowledge: KnowledgeBase | None, location: str | None, turn: int | None,
              listed: set[int] | frozenset[int] = frozenset()) -> list[SaidComment]:
    """The comments "What you said here before" shows: under ``help.character`` (with ``knowledge_base``) and
    ``ram_facts`` (the place is read from the game's memory, so without the facts the section would tell the
    model where it is), those the model made in ``location`` (``KnowledgeBase.note_said``), before ``turn``
    and not on a turn in ``listed`` (the turns whose comment the recent turns already show), newest first, a
    comment with the same words as a newer one left out, at most ``[character] said_here``, each cut to
    ``[character] comment_tokens``. Empty when there is none to show."""
    switches = config.help
    limit = config.character.said_here
    if not (getattr(switches, "character", False) and switches.knowledge_base and switches.ram_facts
            and knowledge is not None and location and limit > 0):
        return []
    out: list[SaidComment] = []
    for item in reversed(knowledge.said_in(location)):
        if (turn is not None and item.turn >= turn) or item.turn in listed:
            continue
        if any(same_words(item.text, o.text) for o in out):
            continue
        out.append(SaidComment(item.turn, cut_text(item.text, config.character.comment_tokens)[0], item.asked))
        if len(out) >= limit:
            break
    return out


def said_here_section(items: Sequence[SaidComment], turn: int | None) -> str:
    """"What you said here before": ``SAID_HERE_LINE``, then one line per comment with how long ago it was
    said (``on turn N`` when this prompt's turn is not known) and, when known, the actions its reply asked for,
    which ran right after it ("(then you asked RUN)", WP8.66), so a line the play did not keep is visible."""
    lines = [SAID_HERE_LINE]
    for item in items:
        if turn is None:
            when = f"On turn {item.turn}"
        else:
            ago = turn - item.turn
            when = f"{ago} turn{'s' if ago != 1 else ''} ago"
        then = f" (then you asked {item.asked})" if item.asked else ""   # what followed the words (WP8.66)
        lines.append(f'- {when}: "{item.text}"{then}')
    return _section(SAID_HERE_TITLE, "\n".join(lines))


def character_section(config, knowledge: KnowledgeBase | None) -> list[tuple[str, str]]:
    """``[("character", section)]`` under ``help.character`` (with ``knowledge_base``), else ``[]``: the sheet
    the model wrote, then ``CHARACTER_LINE``; ``CHARACTER_NONE`` while there is none."""
    if not (getattr(config.help, "character", False) and config.help.knowledge_base):
        return []
    sheet = knowledge.character if knowledge is not None else None
    body = f"{sheet.text}\n{CHARACTER_LINE}" if sheet is not None else CHARACTER_NONE
    return [("character", _section(CHARACTER_TITLE, body))]


def select_knowledge(
    knowledge: KnowledgeBase,
    context: str,
    budget_tokens: int,
    recall: Sequence[str] = (),
    *,
    unmatched: bool = False,
    show_place: bool = False,
    goal_lines: Sequence[str] | None = None,
    exclude: frozenset[str] | set[str] = frozenset(),
) -> tuple[list[Entry], list[Entry]]:
    """Which entries to show in full and which by name only.

    Returns ``(shown, others)``. ``shown`` is the ranked entries that fit the
    budget (after the goals and the recalled entries are counted), then the
    recalled entries; ``others`` is every remaining entry, sorted by name
    (not those put away, ``KnowledgeBase.archived``, which are shown only when they match or are recalled).
    Only entries that match ``context`` are ranked, unless ``context`` has no
    words at all (then every entry ranks 0 and the most recently changed come
    first) or ``unmatched`` is true (the reflection call: every entry, best
    match first, as long as the budget lasts). ``show_place`` makes the budget count the place stamp
    of each entry (see ``_stamp``). ``goal_lines`` are the goal lines as the prompt shows them (with their
    stamps); without them the bare numbered goals are counted. ``exclude``: names of entries that are not
    ranked (``prompt.claim_expiry_turns``, WP8.38); one recalled by name is still shown.
    """
    entries = knowledge.entries
    archived = knowledge.archived   # put away (prompt.knowledge_full "archive"): matched and recalled, never listed
    lines = _goal_lines(knowledge.goals) if goal_lines is None else goal_lines
    used = estimate_tokens("".join(line + "\n" for line in lines))
    recalled: list[Entry] = []
    for name in recall:
        entry = knowledge.get(name)
        if entry is not None and entry not in recalled:
            recalled.append(entry)
            used += _entry_cost(entry, show_place)
    matched_only = not unmatched and bool(match_words(context))
    ranked: list[Entry] = []
    for score, entry in match_entries((*entries, *archived), context):
        if matched_only and score == 0:
            break
        if entry in recalled or entry.name in exclude:
            continue
        cost = _entry_cost(entry, show_place)
        if used + cost <= budget_tokens:
            ranked.append(entry)
            used += cost
    shown = ranked + recalled
    others = sorted((e for e in entries if e not in shown), key=lambda e: name_key(e.name))
    return shown, others


def _trim_block(text: str | None) -> str:
    """``text`` without blank lines around it and without trailing spaces. The indent of its first
    line stays: in a menu shown as a grid the first cell is indented when the cursor is elsewhere
    (``  FIGHT    > BAG``), and taking that off would put the row out of line with the next one."""
    lines = [line.rstrip() for line in (text or "").split("\n")]
    while lines and not lines[0]:
        lines.pop(0)
    while lines and not lines[-1]:
        lines.pop()
    return "\n".join(lines)


SIDE_GOALS_TITLE = "Side goals: things to look at when you are near them"
SET_ASIDE_TITLE = "Goals you set aside"
SET_ASIDE_HINT = "Put one of these back in your goals to take it up again."
SET_ASIDE_FORCED_HINT = "One set aside at the review limit can be taken up again only after a milestone or more that is new."
GUESSES_TITLE = "Things you guessed, not yet checked"
PLACE_NOTES_TITLE = "Your notes on this place"
SET_ASIDE_LADDER_HINT = ("One set aside after you said it did not come from the game can be taken up again only "
                         "after something in the game changes.")
WAITING_TITLE = "Goals waiting for something in the game to change"
WAITING_HINT = "These come back to your goals by themselves when something in the game changes."
PINNED_TITLE = "Goals set by the person running this game"
PINNED_HINT = "These stay until that person takes them off. Work toward them alongside your own goals."


def _pinned_section(knowledge: KnowledgeBase) -> list[tuple[str, str]]:
    """The operator's pinned goals, numbered; no section while there are none."""
    if not knowledge.pinned:
        return []
    return [("pinned", _section(PINNED_TITLE, "\n".join([*_goal_lines(knowledge.pinned), PINNED_HINT])))]


def _set_aside_section(knowledge: KnowledgeBase) -> list[tuple[str, str]]:
    """The goals set aside, one line each; no section while there are none."""
    if not knowledge.set_aside:
        return []
    # goal_review_limit "drop": set aside by the harness; goal_ladder: the model said it was not from the game
    forced = {f.text: f.why for f in knowledge.forced_off}
    tags = {None: " at the review limit", "ladder": " after you said it did not come from the game"}
    def when(a: SetAside) -> str:
        p = knowledge.parked(a.text)
        if p is None or p.times < PARKED_MIN:
            return f"set aside on turn {a.turn}"
        return f"set aside {p.times} times, first on turn {p.first}, last on turn {a.turn}"

    lines = [f"- {a.text}  [{when(a)}{tags.get(forced[a.text], '') if a.text in forced else ''}]"
             for a in knowledge.set_aside]
    hint = [SET_ASIDE_HINT]
    whys = {forced[a.text] for a in knowledge.set_aside if a.text in forced}
    if None in whys:
        hint.append(SET_ASIDE_FORCED_HINT)
    if "ladder" in whys:
        hint.append(SET_ASIDE_LADDER_HINT)
    return [("set_aside", _section(SET_ASIDE_TITLE, "\n".join([*lines, *hint])))]


def _waiting_section(knowledge: KnowledgeBase) -> list[tuple[str, str]]:
    """The goals the goal ladder set to wait (WP8.18), one line each with its reason; no section while
    there are none."""
    if not knowledge.waiting:
        return []
    lines = [f"- {w.text}  [waiting since turn {w.turn}: {w.reason}]" if w.reason
             else f"- {w.text}  [waiting since turn {w.turn}]" for w in knowledge.waiting]
    return [("waiting", _section(WAITING_TITLE, "\n".join([*lines, WAITING_HINT])))]


def _knowledge_sections(
    knowledge: KnowledgeBase,
    context: str,
    budget_tokens: int,
    recall: Sequence[str],
    known_title: str,
    unmatched: bool = False,
    side_goals: bool = False,
    text_seen: bool = False,
    show_place: bool = False,
    now: int | None = None,
    stale_turns: int = 0,
    ages: bool = False,
    next_line: str | None = None,
    target_line: str | None = None,
    goal_notes: Mapping[str, str] | None = None,
    review_lines: Sequence[str] | None = None,
    claims: ClaimChecker | None = None,
    expiry_turns: int = 0,
    memory_names: bool = True,
    entries_shown: list[str] | None = None,
    entries_note: Callable[[list[tuple[str, str | None]]], str | None] | None = None,
) -> list[tuple[str, str]]:
    """``entries_shown``: a list the names of the entries shown in full are added to (WP8.61).
    ``text_seen``: the last action showed text or changed place, so a goal or a side goal may have just
    been done (a line under a list that is not empty says how to take it off). ``show_place``: show where
    each entry and goal was written (``ram_facts``). ``now`` (the prompt's turn), ``stale_turns`` and
    ``ages`` (the reflection: every goal says how old it is) are for the goals' stamps
    (``goal_stamp_text``). ``next_line`` (``NEXT_LINE``) ends the goals section when given.
    ``goal_notes`` (``help.goal_check``) maps a goal or side goal to the adapter's sentence about its
    coordinates, shown on a line under it. ``review_lines`` (the reflection under ``goal_review``, when there
    is a goal to review) is the review section's body, which then takes the place of the goals and the
    side goals. ``claims`` (WP8.38): the negative route claims of the goals, the side goals shown and the entries
    shown are found and logged in it, and under ``claim_check`` (``claims.show``) each gets its line;
    ``expiry_turns`` (``prompt.claim_expiry_turns``, only while lines are shown) leaves out of the matched
    entries one whose claim has an open line and that was last written that many turns before ``now`` or more.
    ``memory_names`` false (``prompt.memory_names``) gives a count in place of the other entries' names.
    ``entries_note`` (under ``help.goal_check``; WP7.80): asked with (text, place written in) of the entries shown, one
    sentence on what the game shows now of the things they speak of, put after them."""
    if review_lines is not None:
        shown, others = select_knowledge(knowledge, context, budget_tokens, recall, unmatched=unmatched,
                                         show_place=show_place, goal_lines=review_lines)
        if entries_shown is not None:
            entries_shown += [e.name for e in shown]
        return [
            *_pinned_section(knowledge),
            ("goals", _section(REVIEW_TITLE, "\n".join(review_lines))),
            *_waiting_section(knowledge),
            *_set_aside_section(knowledge),
            *_entry_sections(shown, others, known_title, show_place, claims, memory_names),
        ]
    goal_lines = _stamped_goal_lines(knowledge, show_place, now, stale_turns, ages, goal_notes, claims)
    hidden = _expired_claims(knowledge, claims, now, expiry_turns)
    shown, others = select_knowledge(knowledge, context, budget_tokens, recall, unmatched=unmatched, show_place=show_place,
                                     goal_lines=goal_lines, exclude=hidden)
    if entries_shown is not None:
        entries_shown += [e.name for e in shown]
    if goal_lines and text_seen:
        goal_lines.append(GOALS_DONE_LINE)
    side_lines = []
    for i, g in enumerate(knowledge.side_goals, start=1):
        stamp = knowledge.side_goal_stamp(g)
        claim = "" if not side_goals else _claim_note(
            claims, "side_goal", g, g, f"side goal {i}", written=stamp.place if stamp else None,
            turn=stamp.turn if stamp else None, about=stamp.about if stamp else None)
        side_lines.append(f"- {g}{goal_stamp_text(stamp, show_place, now, stale_turns, ages, knowledge.parked(g))}{_goal_note(goal_notes, g)}{claim}")
    if side_lines and text_seen:
        side_lines.append(SIDE_GOALS_DONE_LINE)
    side = (
        [("side_goals", _section(SIDE_GOALS_TITLE, "\n".join(side_lines) or NONE_MARKER))]
        if side_goals
        else []
    )
    return [
        *_pinned_section(knowledge),
        ("goals", _section("Your goals", "\n".join([
            *(goal_lines or [NONE_MARKER if knowledge.pinned else NO_GOALS_LINE]), *([next_line] if next_line else []),
            *([target_line] if target_line else [])]))),   # prompt.target_with_goals: the adapter's line, as it is
        *side,
        *_waiting_section(knowledge),
        *_set_aside_section(knowledge),
        *_entry_sections(shown, others, known_title, show_place, claims, memory_names, entries_note),
    ]


def _expired_claims(knowledge: KnowledgeBase, claims: ClaimChecker | None, now: int | None,
                    expiry_turns: int) -> set[str]:
    """The names of the entries ``prompt.claim_expiry_turns`` leaves out of the matched section (WP8.38): only
    while the claims' lines are shown, an entry whose negative claim has an open line (the game showed something
    there not tried yet) and that was last written ``expiry_turns`` turns before ``now`` or more. Each is logged
    as a claim marked hidden."""
    if claims is None or not claims.show or expiry_turns <= 0 or now is None:
        return set()
    hidden: set[str] = set()
    for e in (*knowledge.entries, *knowledge.archived):
        if now - e.changed < expiry_turns:
            continue
        claim = claims.check("entry", e.name, f"{e.name}: {e.text}", e.place, e.changed, record=False)
        if claim is not None and claim.evidence is not None and claim.evidence.open:
            claim.hidden = True
            claims.found.append(claim)
            hidden.add(e.name)
    return hidden


_GOAL_KEYS = ("pinned", "goals", "step", "side_goals", "waiting", "set_aside")


OBSTACLE_TITLE = "Tried before here"
"""The section of the adapter's ``obstacle_record`` text (``help.obstacle_record``, WP7.90)."""


def obstacle_section(config: Config, obstacles: Mapping[str, Any] | None) -> str | None:
    """The section of the adapter's ``obstacle_record`` answer, only under ``obstacle_record`` with ``ram_facts`` and a
    text; its ``contrast`` sentence after the text only under ``obstacle_contrast``. None otherwise."""
    switches = config.help
    if not (obstacles and getattr(switches, "obstacle_record", False) and switches.ram_facts):
        return None
    text = clean_line(str(obstacles.get("text") or ""))
    if not text:
        return None
    contrast = clean_line(str(obstacles.get("contrast") or ""))
    if contrast and getattr(switches, "obstacle_contrast", False):
        text = f"{text} {contrast}"
    return _section(OBSTACLE_TITLE, text)


HERE_BEFORE_TITLE = "What you did here before"
"""The section of the adapter's ``progress_record`` text ``here`` (``help.progress_record``, WP8.60)."""

STANDING_TITLE = "Standing now because of what you did"
"""The section of its text ``standing``."""


def progress_sections(config: Config, progress: Mapping[str, Any] | None) -> list[tuple[str, str]]:
    """The sections of the adapter's ``progress_record`` answer that has text, only under ``progress_record`` with
    ``ram_facts``; nothing otherwise."""
    switches = config.help
    if not (progress and getattr(switches, "progress_record", False) and switches.ram_facts):
        return []
    parts = (("here_before", HERE_BEFORE_TITLE, progress.get("here")), ("standing", STANDING_TITLE, progress.get("standing")))
    return [(name, _section(title, text.strip("\n"))) for name, title, text in parts if (text or "").strip()]


def _insert_progress(sections: list[tuple[str, str]], config: Config, progress: Mapping[str, Any] | None) -> None:
    """Put ``progress_sections`` right after the goal sections (at the end without any)."""
    at = max((i for i, (key, _) in enumerate(sections) if key in _GOAL_KEYS), default=len(sections) - 1) + 1
    sections[at:at] = progress_sections(config, progress)


def _insert_after(head: list[tuple[str, str]], key: str, section: tuple[str, str]) -> None:
    """Put ``section`` right after the section ``key`` in ``head`` (after the goal sections without one)."""
    at = next((i for i, (name, _) in enumerate(head) if name == key), None)
    if at is None:
        _insert_after_goals(head, section)
    else:
        head.insert(at + 1, section)


def _insert_after_goals(head: list[tuple[str, str]], section: tuple[str, str]) -> None:
    """Put ``section`` right after the last of the goal sections in ``head`` (at the end without any)."""
    at = max((i for i, (key, _) in enumerate(head) if key in _GOAL_KEYS), default=len(head) - 1)
    head.insert(at + 1, section)


def _entry_sections(shown: Sequence[Entry], others: Sequence[Entry], known_title: str,
                    show_place: bool, claims: ClaimChecker | None = None,
                    memory_names: bool = True, entries_note=None) -> list[tuple[str, str]]:
    """The entries shown in full (the guesses apart) and the names of the others. ``claims``: an entry
    holding a negative route claim gets its line under it (WP8.38). ``memory_names`` false: one line that
    counts the others in place of their names (``MEMORY_NAMES_COUNT``)."""
    known = [e for e in shown if e.basis != "guess"]
    guesses = [e for e in shown if e.basis == "guess"]

    def line(e: Entry) -> str:
        return _entry_line(e, show_place) + _claim_note(claims, "entry", e.name, f"{e.name}: {e.text}", e.name,
                                                        written=e.place, turn=e.changed, indent="  ")
    known_lines = [line(e) for e in known]       # in the order the prompt shows them
    now_line = entries_note([(f"{e.name}: {e.text}", e.place) for e in known]) if entries_note is not None and known else None
    if now_line:
        known_lines.append(f"({clean_line(now_line)})")
    guessed = (
        [("guesses", _section(GUESSES_TITLE, "\n".join(line(e) for e in guesses)))]
        if guesses
        else []
    )
    if memory_names:
        names = _section("Other things you know (names only)", "\n".join(f"- {e.name}" for e in others) or NONE_MARKER)
    else:
        n = len(others)
        names = _section("Other things you know", MEMORY_NAMES_COUNT.format(
            n=n, things="thing" if n == 1 else "things", are="is" if n == 1 else "are") if n else NONE_MARKER)
    return [
        ("knowledge", _section(known_title, "\n".join(known_lines) or NONE_MARKER)),
        *guessed,
        ("knowledge_names", names),
    ]


def _place_notes_section(knowledge: KnowledgeBase, place: str | None, claims: ClaimChecker | None = None,
                         spots: Mapping[str, str] | None = None) -> tuple[str, str]:
    """The notes on the place the player is in, numbered as ``drop_place_notes`` takes them.
    Called only under ``place_notes`` (which needs ``ram_facts``: the place is read from RAM). ``claims``: a
    note holding a negative route claim gets its line under it (WP8.38), about the note's place first.
    ``spots`` (under ``goal_check``): a note's text to what the adapter says is at its coordinates now, on a line
    under it as under a goal (WP8.59)."""
    lines = [f"{i}. {n.text} (turn {n.turn}){_goal_note(spots, n.text)}" + _claim_note(claims, "place_note", n.text, n.text, f"note {i}",
                                                            written=place, turn=n.turn, about=place, indent="   ")
             for i, n in enumerate(knowledge.place_notes(place), start=1)]
    return ("place_notes", _section(PLACE_NOTES_TITLE, "\n".join(lines) or NONE_MARKER))


def shown_facts(switches: HelpConfig, observation: Observation, battle_record: str | None = None,
                catch_facts: Mapping[str, Any] | None = None, remedy: str | None = None,
                matchup: dict[str, Any] | None = None, move_record: Sequence[str] | None = None) -> str:
    """The facts block a turn's prompt shows under ``ram_facts``: ``battle_record`` (the adapter's facts with the
    record of wild battles fought while catching, WP8.45) under ``battle_record`` with ``knowledge_base``, else
    ``observation.facts_text``. Under ``catch_facts`` (WP8.53) the adapter's facts with its catch lines (after the
    record's lines when those are shown); under ``matchup_record`` (WP8.52) the matchup line after the battle rows
    and the rows of ``matchup["after"]`` that follow them (``with_matchup``); under ``remedy_record`` (WP8.55) the
    remedy line at the end; under ``move_record`` (WP7.91, with ``dialog_text``) the adapter's move record lines
    after everything else."""
    record_shown = bool(battle_record and getattr(switches, "battle_record", False) and switches.knowledge_base)
    text = battle_record if record_shown else (observation.facts_text or "")
    # --- WP8.53, WP8.55 ---
    catch = _catch_facts_text(switches, catch_facts, record_shown)
    if catch is not None:
        text = catch
    if matchup is not None and getattr(switches, "matchup_record", False) and switches.dialog_text:   # WP8.52
        inserted = with_matchup(text, matchup)
        if inserted is not None:
            text = inserted
    if remedy and remedy.strip() and getattr(switches, "remedy_record", False):
        text = f"{text.rstrip()}\n{clean_line(remedy)}" if text.strip() else clean_line(remedy)
    # --- end WP8.53, WP8.55 ---
    if move_record and getattr(switches, "move_record", False) and switches.dialog_text:   # WP7.91
        text = "\n".join([*([text.rstrip()] if text.strip() else []), *(clean_line(x) for x in move_record)])
    return text


def _catch_facts_text(switches: HelpConfig, catch_facts: Mapping[str, Any] | None, record_shown: bool) -> str | None:
    """The facts with the catch lines (WP8.53) under ``catch_facts`` (with ``ram_facts`` and ``knowledge_base``),
    the battle record's lines before them when those are shown; else None."""
    if not (catch_facts and catch_facts.get("lines") and getattr(switches, "catch_facts", False)
            and switches.ram_facts and switches.knowledge_base):
        return None
    text = catch_facts.get("facts_text_record" if record_shown else "facts_text")
    return text if isinstance(text, str) and text.strip() else None


def shown_catch_facts(config, catch_facts: Mapping[str, Any] | None) -> str | None:
    """The catch lines this prompt shows (WP8.53), joined, or None."""
    if _catch_facts_text(config.help, catch_facts, False) is None:
        return None
    return "\n".join(catch_facts["lines"])


def with_matchup(facts: str, matchup: dict[str, Any]) -> str | None:
    """``facts`` with the matchup line (WP8.52) right after its ``anchor`` row (the adapter's last opponent or
    active row) and after the rows of ``after`` that follow it (``battle_record``'s lines); None when there is no
    line or the anchor is not in ``facts``."""
    line, anchor = matchup.get("line"), matchup.get("anchor")
    if not isinstance(line, str) or not line.strip() or not isinstance(anchor, str):
        return None
    rows = facts.split("\n")
    if anchor not in rows:
        return None
    at = len(rows) - 1 - rows[::-1].index(anchor) + 1
    after = set(matchup.get("after") or ())
    while at < len(rows) and rows[at] in after:
        at += 1
    return "\n".join([*rows[:at], clean_line(line), *rows[at:]])


def shown_every_turn(switches: HelpConfig, observation: Observation, also: Sequence[str] = ()) -> str:
    """The text a memory write is checked against for restating (``memory.restate_share``): the facts
    block when ``ram_facts`` shows it, else nothing (and the rule does nothing). ``also``: lines the prompt
    inserted into the facts that turn (WP8.52: the matchup line when it rendered), so that a copy is refused."""
    if not switches.ram_facts:
        return ""
    facts = observation.facts_text or ""
    extra = [a for a in also if a]
    return "\n".join([facts, *extra]) if extra else facts


# --------------------------------------------------------------------------
# Building
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Prompt:
    messages: list[dict[str, Any]]
    """OpenAI chat-completions messages: one system, one user."""
    text: str
    """The whole prompt as plain text, image replaced by a placeholder. For the turn log."""
    image_png: bytes | None
    """The PNG that was sent (after upscaling), or None when there was no image."""
    sections: tuple[tuple[str, str], ...]
    """``(name, text)`` for each part in order, rules first. For size accounting."""
    said_here: tuple[SaidComment, ...] = ()
    """The model's earlier comments "What you said here before" showed (``help.character``), newest first;
    empty when the section was not built. For the turn log."""
    spans: tuple[dict[str, Any], ...] = ()
    """Where each part lies in ``text`` (``section_spans``): logged as ``extra["prompt_sections"]`` so the web
    console can split a recorded prompt and say what each part cost (WP8.35). Never part of the prompt."""
    entries_shown: tuple[str, ...] = ()
    """Names of the memory entries shown in full, for ``KnowledgeBase.note_shown`` (WP8.61)."""


SECTION_SWITCHES: dict[str, str | None] = {
    "rules": None, "tips": "tips", "character": "character", "said_here": "character", "summary": "turn_summary",
    "notes": "notes", "events": "event_log", "asked": "asked_line", "game_knowledge": "game_knowledge",
    "recap": "recap", "journey": "journey", "pinned": "knowledge_base",
    "goals": "knowledge_base", "step": "intent", "side_goals": "side_goals", "set_aside": "knowledge_base",
    "waiting": "goal_ladder", "here_before": "progress_record", "standing": "progress_record",
    "obstacles": "obstacle_record",
    "guesses": "knowledge_base", "knowledge": "knowledge_base", "knowledge_names": "knowledge_base",
    "place_notes": "place_notes", "history": None, "facts": "ram_facts", "map": "tile_grid",
    "explored": "exploration_map", "seen_text": "dialog_text", "dialog": "dialog_text", "screenshot": "screenshot",
    "feedback": "action_feedback", "knowledge_notice": "knowledge_base", "nudge": "loop_detection",
    "operator": None, "hint": None,
}
"""The help switch that adds each part of a turn's prompt (None: always there, or added by the operator). The
tips section is also shown, without the switch, while the operator has tips. The lines of ``claim_check`` and
``clues`` have no part of their own: they sit in the goals, the memory, the notes and the result; nor do those of
``battle_record`` and ``matchup_record`` (WP8.52), which sit in the facts, nor the line of ``goal_tie``, which sits after the exploration target's
(in "Explored so far", or in "Your goals" under ``prompt.target_with_goals``)."""


def section_spans(system: str, head: Sequence[tuple[str, str]], tail: Sequence[tuple[str, str]],
                  placeholder: str) -> tuple[dict[str, Any], ...]:
    """Each part of a prompt's ``text`` as ``{"name", "title", "switch", "start", "end", "chars", "tokens"}``,
    in order. The ranges tile the text exactly (each part's range takes the glue after it: the blank line, the
    "=== USER ===" line after the rules, the image placeholder after the screenshot heading), so their
    ``chars`` add up to ``len(text)``; ``tokens`` is ``estimate_tokens`` of the part's own text (without glue).
    Built from the same pieces as ``text`` in ``build_prompt``; changes nothing in it."""
    pieces: list[tuple[str, str, str]] = []  # (name, own text, glue after it)
    head_glue = "\n\n=== USER ===\n"
    pieces.append(("rules", system, head_glue))
    for i, (name, text) in enumerate(head):
        last = i == len(head) - 1
        glue = "\n\n" if not last else ("\n\n" + placeholder if placeholder else "") + ("\n\n" if tail else "\n")
        pieces.append((name, text, glue))
    for i, (name, text) in enumerate(tail):
        pieces.append((name, text, "\n\n" if i < len(tail) - 1 else "\n"))
    out: list[dict[str, Any]] = []
    start = len("=== SYSTEM ===\n")
    for n, (name, text, glue) in enumerate(pieces):
        begin = 0 if n == 0 else start
        end = start + len(text) + len(glue)
        title = text[3:].split("\n", 1)[0] if text.startswith("## ") else name
        out.append({"name": name, "title": title, "switch": SECTION_SWITCHES.get(name), "start": begin, "end": end,
                    "chars": end - begin, "tokens": estimate_tokens(text)})
        start = end
    return tuple(out)


def _section(title: str, body: str) -> str:
    return f"## {title}\n{body}"


def _goals_target(config, observation) -> str | None:
    """The exploration target's line when it is shown at the end of "Your goals" and not at the end of
    "Explored so far": ``prompt.target_with_goals`` with ``explore_target``, ``exploration_map`` and
    ``knowledge_base`` on and a line to show. The words are the adapter's, unchanged; only the place
    differs. Over the Nov 30, 2026 ladder runs the line at the end of the explored section was
    followed on 1 to 25% of the turns it was shown, while every model followed its goals."""
    switches = config.help
    text = (observation.target_text or "").strip()
    if (config.prompt.target_with_goals and switches.explore_target and switches.exploration_map
            and switches.knowledge_base and text):
        return text
    return None


GOAL_TIE_OWN = "For your goal 1:"
GOAL_TIE_PINNED = "For the first goal the person running this game set:"
"""The words in front of the goal-tie line (WP8.46): the model's goal 1, or the operator's first pinned goal."""


def _tie_in_goals(config) -> bool:
    """The goal-tie line (``goal_tie``, WP8.46) goes at the end of "Your goals", where the exploration target's
    line goes under ``prompt.target_with_goals`` (``_goals_target``), whether or not a target is shown this
    turn; else at the end of "Explored so far", right after the target's line."""
    switches = config.help
    return bool(config.prompt.target_with_goals and switches.explore_target and switches.exploration_map
                and switches.knowledge_base)


def shown_goal_tie(config, goal_tie: str | None) -> str | None:
    """The goal-tie line this prompt shows: ``goal_tie`` under the switch (with ``exploration_map``,
    ``knowledge_base`` and ``ram_facts``), else None."""
    switches = config.help
    if not (goal_tie and goal_tie.strip() and getattr(switches, "goal_tie", False) and switches.exploration_map
            and switches.knowledge_base and switches.ram_facts):
        return None
    return clean_line(goal_tie)


def next_line(plan: NextPlan | None, turn: int | None, shown_turns: int) -> str | None:
    """``NEXT_LINE`` for ``plan`` in the prompt of ``turn``: in the ``shown_turns`` prompts after the turn it
    was written on (0: never), else None."""
    if plan is None or turn is None or not 0 < turn - plan.turn <= shown_turns:
        return None
    return NEXT_LINE.format(turn=plan.turn, text=_quoted(plan.text))


def explore_offer_text(turns_left: int) -> str:
    """The sentence that offers the explore action, with ``turns_left`` turns of the offer after this one."""
    when = ("on this turn only" if turns_left <= 0 else "on this turn or the next one" if turns_left == 1
            else f"on this turn or one of the next {turns_left}")
    return EXPLORE_OFFER.format(when=when)


def walk_reminder_text(n: int, of: int) -> str:
    """The reminder that the walk actions exist, after being blocked on ``n`` of the last ``of`` turns."""
    return WALK_REMINDER.format(n=n, of=of)


def build_prompt(
    config: Config,
    adapter_text: str,
    observation: Observation,
    feedback: str | None,
    history: History,
    notes: Notes | None = None,
    summary: str | None = None,
    nudge: str | None = None,
    hint: str | None = None,
    seen_text: Sequence[str] = (),
    knowledge: KnowledgeBase | None = None,
    recall: Sequence[str] = (),
    knowledge_notice: str | None = None,
    untried: str | None = None,
    operator_note: str | None = None,
    blocked_turns: tuple[int, int] | None = None,
    turn: int | None = None,
    place_changed: bool = False,
    area_notice: bool = False,
    escalation: Escalation | None = None,
    plan: NextPlan | None = None,
    plan_missing: bool = False,
    goal_notes: Mapping[str, str] | None = None,
    place_spots: Mapping[str, str] | None = None,
    explore_offer: int | None = None,
    tips: Sequence[Tip] | None = None,
    recaps: Sequence[str] = (),
    game_knowledge: str | None = None,
    step_text: str | None = None,
    claims: ClaimChecker | None = None,
    claim_test_offer: str | None = None,
    battle_record: str | None = None,
    goal_tie: str | None = None,
    journey: str | None = None,
    catch_facts: Mapping[str, Any] | None = None,
    remedy: str | None = None,
    matchup: dict[str, Any] | None = None,
    memory_feedback: str | None = None,
    progress: Mapping[str, Any] | None = None,
    entries_note: Callable[[list[tuple[str, str | None]]], str | None] | None = None,
    move_record: Sequence[str] | None = None,
    obstacles: Mapping[str, Any] | None = None,
) -> Prompt:
    """Assemble one turn's prompt. See the module docstring for the layout.

    ``goal_tie`` (WP8.46) is the line tying the first goal to something reachable (the loop builds it from the
    adapter's ``goal_tie``, with the words for whose goal it is in front), shown only under ``goal_tie`` (with
    ``exploration_map``, ``knowledge_base`` and ``ram_facts``): right after the exploration target's line, at the
    end of "Explored so far", or at the end of "Your goals" under ``prompt.target_with_goals`` (``_tie_in_goals``).
    None or the switch off: nothing.

    ``journey`` (WP8.47) is the line of the go_to trip the loop keeps open (``journey.JourneyKeeper.line``), given
    only on a turn the player is free to walk (after a crossing too); shown as its own section right
    before the goals, only under ``journey``. None or the switch off: nothing.

    ``catch_facts`` (WP8.53) is the adapter's ``catch_facts`` answer (its lines and the facts block with them,
    without and with the battle record's lines), shown in place of the facts only under ``catch_facts``;
    ``remedy`` (WP8.55) is the adapter's remedy line, put at the end of the facts only under ``remedy_record``.
    None or the switches off: the facts as before, byte for byte.
    ``matchup`` (WP8.52) is the adapter's ``matchup_line`` answer for this decision reading (``{"line", "anchor"}``,
    plus ``after``: the rows of ``battle_record`` shown after the anchor), its line put into the facts only under
    ``matchup_record`` (``with_matchup``); None or the switch off: nothing.

    ``move_record`` (WP7.91) is the adapter's ``move_record`` lines (the Pokémon's own record with its moves, on the
    screens where a move is learned or forgotten), put at the end of the facts only under ``move_record`` (with
    ``dialog_text``). None or the switch off: nothing.

    ``progress`` (WP8.60) is the adapter's ``progress_record`` answer: up to two sections after the goals and their
    lists, before the recaps, only under ``progress_record`` (``progress_sections``). None or the switch off: nothing.

    ``obstacles`` (WP7.90) is the adapter's ``obstacle_record`` answer: a section "Tried before here" right after the
    result of the last action, only under ``obstacle_record`` (``obstacle_section``). None or the switch off: nothing.

    ``battle_record`` (WP8.45) is the adapter's ``battle_record`` facts block for this turn (the facts with the
    record of the player's own wild battles fought while catching in them), shown in place of
    ``observation.facts_text`` only under ``battle_record`` (with ``ram_facts`` and ``knowledge_base``); None or
    the switch off: the facts as observed.

    ``claim_test_offer`` (WP8.43) is the sentence of a claim's test the loop has open on this turn
    (``claims.claim_test_offer_text``); the Notice section ends with it, only under ``claim_test`` (which needs
    ``loop_detection``). None: the test is not mentioned at all.

    ``step_text`` is the body of "Your current step" (``intent.StepKeeper.prompt_text``: the model's step, the
    "Back to your step" form after an interruption, or the one line that it ran out), shown right after "Your
    goals" only under ``intent`` (which needs ``knowledge_base``); nothing when None or with the switch off.

    ``claims`` (WP8.38; ``harness.core.claims``): the loop's checker for this prompt, which asks the adapter's
    ``claim_evidence``. The negative route claims in the goals, the side goals shown, the entries shown and the
    notes on this place are found and recorded in it whatever the switches say (the loop logs them); the line
    under each is shown only under ``claim_check`` (with ``knowledge_base`` and ``ram_facts``), and
    ``prompt.claim_expiry_turns`` takes effect only then. ``prompt.memory_names`` false gives a count in place
    of the names of the entries not shown.

    ``recaps`` are the lines of "What you did earlier" (``recap.recap_section_lines``, the loop's
    ``RecapKeeper``), shown only under ``recap`` (which needs ``knowledge_base``), after the goals and the
    goal lists and before the entries; nothing at all when empty or with the switch off.

    ``game_knowledge`` is the adapter's ``game_knowledge`` text for this turn (WP8.33): shown after the events
    and the asked line, before the goals, only under ``game_knowledge`` (``game_knowledge_section``).

    ``tips`` are the tips this prompt shows (the loop's tip book, WP8.29); None: the config's own
    (``tips_section``) for ``observation.location``.

    ``explore_offer`` is set (to the turns the explore action is still offered after this one) only on
    a turn the loop offers it; the Notice section then ends with ``explore_offer_text``, only under
    ``explore_action`` (which needs ``loop_detection``). None: the action is not mentioned at all.

    ``goal_notes`` maps a goal or side goal to what the adapter says is at its coordinates now
    (``Adapter.spot_of``; the loop asks on every prompt): shown under the goal only with ``goal_check``.
    ``place_spots`` is the same for the notes on this place, by the note's text (WP8.59), with ``goal_check`` too.
    ``Observation.events_text`` is shown before the goals only with ``event_log``.

    ``escalation`` is the stuck detector's ``Escalation`` on a turn where notices were ignored (None
    otherwise): under ``loop_detection`` the Notice section is ``escalation_text`` in place of ``nudge``
    (with ``untried`` after it under ``exploration_map``). ``plan`` is the ``next`` the model wrote after
    the previous escalation of the series, ``plan_missing`` that it wrote none (the loop decides both).

    ``turn`` is this prompt's turn (for how old each goal is; None: no ages). ``place_changed``: the last
    action took the player to another place (the loop compares ``Observation.location``), so a goal may
    be finished; the goals then end with the line asking that, as after a turn that showed text.
    ``area_notice``: the nudge is the area notice (the stuck detector's ``area`` event); with goals to
    show, one sentence asking whether one of them is finished or wrong is added to it.

    ``untried`` is ``Observation.untried_text`` on a turn where the area notice fires (None
    otherwise): it is added to the end of the notice, and only when ``exploration_map`` is on.

    ``blocked_turns`` is ``(n, of)`` on a turn where the walk reminder fires (``stuck.WalkReminder``:
    the model was blocked on ``n`` of its last ``of`` turns), None otherwise. The reminder that the
    walk actions exist is added to the notice, only when ``loop_detection`` and ``pathfinder`` are on.

    ``operator_note`` says what a human changed since the last prompt besides a hint (the
    goals, the game through a testing command); it is shown, labelled, right before the hint.

    ``seen_text`` is ``ActResult.seen_text`` of the previous turn: text that
    went by while acting. It is shown only under ``dialog_text``.
    ``knowledge``, ``recall`` (the names the last reply asked for) and
    ``knowledge_notice`` (what became of the last reply's memory writes, or of
    its comment, when there is something to say) are used only under
    ``knowledge_base``; the notice also under ``commentary``.
    """
    switches = config.help
    tie_line = shown_goal_tie(config, goal_tie)
    tie_in_goals = tie_line is not None and _tie_in_goals(config)

    system = rules_text(
        switches.notes,
        adapter_text,
        screenshot=switches.screenshot,
        auto_advance_text=switches.auto_advance_text,
        dialog_text=switches.dialog_text,
        knowledge=switches.knowledge_base,
        commentary=switches.commentary,
        side_goals=switches.side_goals,
        pathfinder=switches.pathfinder,
        walk_around=switches.walk_around,
        facts=switches.ram_facts,
        place_notes=switches.place_notes,
        comments_shown=comments_in_history(config),
        next_field=switches.loop_detection,
        menu_choice=bool(switches.menu_choice),
        character=bool(getattr(switches, "character", False)),
        naming=bool(switches.naming),
        turn_action=bool(getattr(switches, "turn_action", False)),
        intent=bool(getattr(switches, "intent", False)),
        monologue=config.character.monologue,
    )

    entries_shown: list[str] = []
    # Parts that come before the image. The character comes right after the tips: it changes as rarely.
    head: list[tuple[str, str]] = tips_section(config, tips, observation.location) + character_section(config, knowledge)
    shown, left_out = history.shown(observation.episode)
    comments_shown = comments_in_history(config)
    said = said_here(config, knowledge, observation.location, turn,
                     {e.turn for e in shown if e.comment} if comments_shown else set())
    if said:
        head.append(("said_here", said_here_section(said, turn)))

    if switches.turn_summary and summary and summary.strip():
        head.append(("summary", _section("Summary of earlier turns", summary.strip())))

    if switches.notes:
        lines = notes.render(show_location=switches.ram_facts) if notes is not None else []
        head.append(("notes", _section("Your notes", "\n".join(lines) or NONE_MARKER)))

    if switches.event_log and switches.ram_facts and (observation.events_text or "").strip():
        head.append(("events", _section(EVENTS_TITLE, observation.events_text.strip("\n"))))
    if switches.asked_line and switches.ram_facts and (observation.asked_text or "").strip():
        head.append(("asked", _section(ASKED_TITLE, observation.asked_text.strip("\n"))))
    head += game_knowledge_section(config, game_knowledge)
    if getattr(switches, "journey", False) and journey and journey.strip():
        head.append(("journey", _section(JOURNEY_TITLE, clean_line(journey))))

    if switches.knowledge_base:
        kb = knowledge if knowledge is not None else KnowledgeBase()
        # memory is matched on the result line as the game gave it: a line the core adds to it (said_vs_pressed,
        # WP8.54) must not change which entries are shown (the user's decision, Dec 8, 2026)
        context = knowledge_context(switches, observation, feedback if memory_feedback is None else memory_feedback,
                                    seen_text)
        if claims is not None:
            claims.show = bool(getattr(switches, "claim_check", False) and switches.ram_facts)
            claims.person_show = bool(getattr(switches, "person_check", False) and switches.ram_facts)
            claims.person_quote = bool(switches.dialog_text)      # what they said only under dialog_text
        head += _knowledge_sections(
            kb, context, config.prompt.knowledge_shown_tokens, recall, "What you know that matches now",
            side_goals=switches.side_goals, text_seen=place_changed or any(t and t.strip() for t in seen_text),
            show_place=switches.ram_facts, now=turn, stale_turns=config.prompt.goal_stale_turns,
            next_line=next_line(kb.next_plan, turn, config.prompt.next_turns),
            target_line="\n".join(x for x in (_goals_target(config, observation), tie_line if tie_in_goals else None)
                                  if x) or None,
            goal_notes=goal_notes if switches.goal_check and switches.ram_facts else None,
            claims=claims, expiry_turns=config.prompt.claim_expiry_turns, memory_names=config.prompt.memory_names,
            entries_shown=entries_shown,
            entries_note=entries_note if switches.goal_check and switches.ram_facts else None,
        )
        if getattr(switches, "intent", False) and step_text and step_text.strip():
            _insert_after(head, "goals", ("step", _section(STEP_TITLE, clean_line(step_text))))
        if getattr(switches, "recap", False) and recaps:
            _insert_after_goals(head, ("recap", _section(RECAP_TITLE, "\n".join(recaps))))
        if switches.place_notes:
            head.append(_place_notes_section(kb, observation.location, claims,
                                             place_spots if switches.goal_check and switches.ram_facts else None))
    _insert_progress(head, config, progress)       # WP8.60

    turns = _history_lines(shown, switches, config.prompt.history_text_tokens, comments=comments_shown,
                           reasoning_turns=config.prompt.reasoning_turns,
                           reasoning_tokens=config.prompt.reasoning_tokens)
    if left_out:
        turns.insert(0, f"({left_out} earlier turn{'s' if left_out != 1 else ''} of what is going on now not shown.)")
    head.append(("history", _section("Recent turns, oldest first", "\n".join(turns) or NONE_MARKER)))

    if switches.ram_facts:
        head.append(("facts", _section("Facts", shown_facts(switches, observation, battle_record, catch_facts,
                                                            remedy, matchup, move_record).strip()
                                       or NONE_MARKER)))

    if switches.tile_grid:
        shown_map = observation.map_text
        if switches.exploration_map and observation.map_memory_text is not None:
            shown_map = observation.map_memory_text  # the same map with what the memory knows of the things on it
        head.append(("map", _section("Map of the screen", (shown_map or "").strip("\n") or NONE_MARKER)))

    if switches.exploration_map:
        explored = observation.explored_text
        if switches.pathfinder and observation.explored_reach_text is not None:
            explored = observation.explored_reach_text  # the planner's marks are help of the pathfinder
        explored = (explored or "").strip("\n")
        if explored and switches.pathfinder:
            unreached = any(mark in explored for mark in _UNREACHED)
            explored += "\n" + (EXPLORED_WALK_LINE_REACHED if unreached else EXPLORED_WALK_LINE)
        if switches.visit_record and (observation.route_text or "").strip():
            explored = (explored + "\n" if explored else "") + observation.route_text.strip()  # its own switch
        if switches.explore_target and (observation.target_text or "").strip() and not _goals_target(config, observation):
            explored = (explored + "\n" if explored else "") + observation.target_text.strip()  # its own switch
        if tie_line is not None and not tie_in_goals:
            explored = (explored + "\n" if explored else "") + tie_line  # help.goal_tie, right after the target
        head.append(("explored", _section("Explored so far", explored or NONE_MARKER)))

    if switches.dialog_text:
        seen = "\n\n".join(t.strip() for t in seen_text if t and t.strip())
        if seen:
            head.append(("seen_text", _section("Text shown during your last action", seen)))

        dialog = _trim_block(observation.dialog_text)
        head.append(("dialog", _section("Dialog", dialog or NONE_MARKER)))
        _note_absent_buttons(head, "dialog", "seen_text", "history")

    image_png: bytes | None = None
    if switches.screenshot:
        image_png = upscale_png(observation.screenshot, config.prompt.upscale)
        head.append(("screenshot", "## Current screenshot"))

    # Parts that come after the image.
    tail: list[tuple[str, str]] = []

    notice = clean_line(knowledge_notice or "") if (switches.knowledge_base or switches.commentary) else ""
    if switches.action_feedback:
        line = clean_line(feedback or "")
        if notice:
            line = f"{line} {notice}" if line else notice
        tail.append(("feedback", _section("Result of your last action", line or NONE_MARKER)))
    elif notice:
        title = "About your memory" if switches.knowledge_base else "About your last answer"
        tail.append(("knowledge_notice", _section(title, notice)))

    tried = obstacle_section(config, obstacles)      # WP7.90
    if tried:
        tail.append(("obstacles", tried))

    if switches.loop_detection:
        notices = []
        if escalation is not None:  # replaces the ordinary nudge of this turn
            notices.append(escalation_text(config, escalation, knowledge, turn, plan, plan_missing))
            if untried and untried.strip() and switches.exploration_map:
                notices.append(clean_line(untried))
        elif nudge and nudge.strip():
            notices.append(clean_line(nudge))
            if area_notice and switches.knowledge_base and knowledge is not None and (
                knowledge.goals or (switches.side_goals and knowledge.side_goals)
            ):
                notices.append(AREA_GOALS_LINE)
            if untried and untried.strip() and switches.exploration_map:
                notices.append(clean_line(untried))
        if blocked_turns and switches.pathfinder:
            notices.append(walk_reminder_text(*blocked_turns))
        if explore_offer is not None and switches.explore_action:
            notices.append(explore_offer_text(explore_offer))
        if claim_test_offer and getattr(switches, "claim_test", False):
            notices.append(clean_line(claim_test_offer))
        if notices:
            tail.append(("nudge", _section("Notice", " ".join(notices))))

    if operator_note and operator_note.strip():
        tail.append(("operator", _section("Change made by a human", clean_line(operator_note))))

    if hint and hint.strip():
        tail.append(("hint", _section("Hint from a human", clean_line(hint))))

    head_text = "\n\n".join(text for _, text in head)
    tail_text = "\n\n".join(text for _, text in tail)

    content: list[dict[str, Any]]
    placeholder = ""
    if image_png is not None:
        url = "data:image/png;base64," + base64.b64encode(image_png).decode("ascii")
        content = [{"type": "text", "text": head_text}, {"type": "image_url", "image_url": {"url": url}}]
        if tail_text:
            content.append({"type": "text", "text": tail_text})
        width, height = _png_size(image_png)
        placeholder = f"[image: current screenshot, {width}x{height} PNG]"
    else:
        content = [{"type": "text", "text": "\n\n".join(t for t in (head_text, tail_text) if t)}]

    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": content},
    ]

    user_pieces = [head_text]
    if placeholder:
        user_pieces.append(placeholder)
    if tail_text:
        user_pieces.append(tail_text)
    text = "=== SYSTEM ===\n" + system + "\n\n=== USER ===\n" + "\n\n".join(user_pieces) + "\n"

    sections = (("rules", system), *head, *tail)
    return Prompt(messages=messages, text=text, image_png=image_png, sections=sections, said_here=tuple(said),
                  spans=section_spans(system, head, tail, placeholder), entries_shown=tuple(entries_shown))


# --------------------------------------------------------------------------
# Reflection
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class ReflectionReason:
    """Why the loop paused for a reflection. Worded by ``build_reflection_prompt``."""

    event: str | None = None
    """The adapter's plain label (``ActResult.reflect``), such as "a battle ended"."""
    milestone: bool = False
    """A milestone was reached in the turn just played."""
    interval: bool = False
    """``prompt.reflection_interval`` turns passed without a reflection."""
    turns: int = 0
    """Turns since the last reflection, or since the start."""
    first: bool = True
    """No reflection was made before in this trial."""
    area: int = 0
    """The area notice fired: the model met almost nothing new (no new ground, person or text)
    for this many turns (0: it did not)."""
    untried: str | None = None
    """``Observation.untried_text`` at that moment; shown only under ``exploration_map``."""
    untried_place: str | None = None
    """The location label ``untried`` was made in, set only when the player has left it since:
    the list is then introduced with the place (under ``ram_facts``). Until Nov 29, 2026 a list of
    the lab's tiles was shown beside "Location: Pallet Town", and the model made goals of its
    coordinates in the wrong place for 80 turns."""
    escalation: Escalation | None = None
    """The stuck detector escalated on the turn this reflection follows (notices ignored). Under
    ``loop_detection`` the reflection is built for that (see the module docstring); ``area`` is then 0."""
    plan: NextPlan | None = None
    """With ``escalation``: the ``next`` the model wrote after the previous escalation of the series."""
    plan_missing: bool = False
    """With ``escalation``: the model wrote no ``next`` after the previous escalation of the series."""


@dataclass(frozen=True)
class GoalReviewContext:
    """What the loop knows for a goal review (``goal_review``) beyond the knowledge base itself."""

    limit: int = 3
    """``prompt.goal_review_keeps``: a goal kept through this many reviews in a row must, at the next,
    be finished, dropped, or kept with a new plan (0: no limit)."""
    progressed: bool = False
    """A milestone was reached, or many new things were met, since the last review: no goal is at the
    limit in this one (``KnowledgeBase.at_review_limit``)."""
    since_new: int | None = None
    """Turns since the model last met something new (the stuck detector's novelty), None when not known.
    Shown only under ``loop_detection``, which is where novelty is spoken of."""
    limit_mode: str = "plan"
    """``prompt.goal_review_limit``: ``plan`` (a keep at the limit needs a new ``next``) or ``drop`` (no keep
    at the limit: ``done`` or ``drop``, else the harness sets the goal aside)."""
    min_turns: int = 0
    """``prompt.goal_review_turns``: the reviews in a row must also span this many turns."""
    now: int | None = None
    """The turn this review runs after."""


REVIEW_TITLE = "Your goals: give each one a verdict"


def _review_label_text(kind: str, label: str) -> str:
    return f"Goal {label}" if kind == GOAL else f"Side goal {label}"


def _review_lines(
    knowledge: KnowledgeBase, ctx: GoalReviewContext, switches: HelpConfig, now: int | None,
    stale_turns: int, notes: Mapping[str, str] | None, claims: ClaimChecker | None = None,
) -> list[str]:
    """The review section's body: under ``loop_detection`` one line on when something new was last met,
    then one block per goal (and with ``side_goals`` per side goal): its label and text with its tag, the
    adapter's note under ``goal_check``, how many reviews it was kept through and the plan written when
    last kept, and, at the limit, what a keep needs. Facts the core holds; nothing about the game. ``claims``
    (WP8.38, WP8.41): a goal holding a negative route claim gets its line under it, as in the goals section."""
    show_place = switches.ram_facts
    lines: list[str] = []
    if switches.loop_detection and ctx.since_new is not None:
        lines.append(f"You last met something new (new ground, a person or text) {_turns_ago(ctx.since_new)}.")
    for kind, label, goal in knowledge.review_targets(switches.side_goals):
        stamp = knowledge.goal_stamp(goal) if kind == GOAL else knowledge.side_goal_stamp(goal)
        claim = _claim_note(claims, "goal" if kind == GOAL else "side_goal", goal, goal,
                            _review_label_text(kind, label).lower(), written=stamp.place if stamp else None,
                            turn=stamp.turn if stamp else None, about=stamp.about if stamp else None)
        lines.append(f"{_review_label_text(kind, label)}: {goal}"
                     f"{goal_stamp_text(stamp, show_place, now, stale_turns, True, knowledge.parked(goal))}{_goal_note(notes, goal)}{claim}")
        record = knowledge.goal_review(kind, goal)
        if record is None or record.kept == 0:
            continue
        times = "1 review" if record.kept == 1 else f"{record.kept} reviews"
        line = f"     Kept through {times}"
        if record.first is not None and now is not None:
            line += f", the first on turn {record.first} ({_turns_ago(now - record.first)})"
        line += "."
        if record.plan:
            line += f' Your plan when you last kept it (turn {record.plan_turn}): "{record.plan}"'
        lines.append(line)
        if knowledge.at_review_limit(kind, goal, ctx.limit, ctx.progressed, ctx.now, ctx.min_turns):
            between = []
            if switches.ram_facts:
                between.append("no milestone")
            if switches.loop_detection:
                between.append("little new met")
            gap = f", with {' and '.join(between)} in between" if between else ""
            if ctx.limit_mode == "drop":
                lines.append(f'     At the limit (kept at your last {record.streak} reviews in a row{gap}): "keep" '
                             'is not accepted now. Answer "done" or "drop"; if it is kept, it is set aside for you.')
                continue
            new = "from that plan" if record.plan else "for it"
            lines.append(f'     At the limit (kept at your last {record.streak} reviews in a row{gap}): '
                         f'keep it only with "next" in its item, saying what you will do differently {new}.')
    return lines


def _between_words(switches: HelpConfig) -> str:
    between = []
    if switches.ram_facts:
        between.append("no milestone")
    if switches.loop_detection:
        between.append("little new met")
    return f" with {' and '.join(between)} in between" if between else ""


def forced_aside_text(kind: str, label: str, goal: str, streak: int, switches: HelpConfig) -> str:
    """The sentence the model is shown on its next turn when the harness set a goal aside at the review
    limit (``prompt.goal_review_limit`` ``drop``): what, and why, in the words of the review block."""
    name = _review_label_text(kind, label)
    return (f'{name} ("{_short_text(goal, 60)}") was set aside for you at the review limit: you kept it through '
            f'{streak} review{"" if streak == 1 else "s"} in a row{_between_words(switches)}.')


def review_retry_text(missing: Sequence[tuple[str, str, str, object, str | None]]) -> str:
    """The follow-up message when a review left goals without a usable verdict. ``missing`` holds
    ``(kind, label, why, sent, last_plan)`` per goal (``why`` from ``memory.resolve_review``, ``sent``
    the verdict that was sent when it was not one). Asks for those items only."""
    parts = []
    first = None
    for kind, label, why, sent, plan in missing:
        name = _review_label_text(kind, label).lower()
        if why == "bad_verdict":
            shown = sent if isinstance(sent, str) else json.dumps(sent, ensure_ascii=False, default=str)
            what = f'"{_short_text(shown)}" is not a verdict: use "keep", "done" or "drop"'
        elif why == "no_reason":
            what = '"keep" needs "because": one sentence on why it is still worth it'
        elif why == "limit_keep":
            what = 'it is at the limit: "keep" is not accepted, answer "done" or "drop"'
        elif why == "no_new_next":
            what = ('it is at the limit: "keep" needs "next" with a plan different from your last one for it, '
                    f'"{plan}"' if plan else 'it is at the limit: "keep" needs "next" with your plan for it')
        else:
            what = "no verdict"
        parts.append(f"{name} ({what})")
        if first is None:
            first = label if kind == GOAL else f'"{label}"'
    example = '{"review": [{"goal": ' + str(first) + ', "verdict": "keep", "because": "..."}]}'
    return ("Your review left these goals without a usable verdict: " + "; ".join(parts) + ". "
            f"Reply with only one JSON object like {example}, with one item for each of these goals and "
            "nothing else. The rest of your answer is kept.")


def _short_text(text: str, limit: int = 40) -> str:
    text = clean_line(text)
    return text if len(text) <= limit else text[: limit - 3].rstrip() + "..."


def _untried_of(reason: ReflectionReason, switches: HelpConfig) -> str:
    text = clean_line(reason.untried or "")
    if reason.untried_place and switches.ram_facts:
        place = clean_line(reason.untried_place)
        return (f"This was noted in {place}, where you were then (you have left it since; the coordinates "
                f"are of {place}): {text}")
    return text


def _reason_text(reason: ReflectionReason, switches: HelpConfig) -> str:
    escalated = reason.escalation is not None and switches.loop_detection
    lines: list[str] = []
    if escalated:
        lines.append(escalation_facts(reason.escalation, switches.ram_facts, results=switches.action_feedback,
                                      plan=reason.plan, plan_missing=reason.plan_missing))
        if reason.untried and switches.exploration_map:
            lines.append(_untried_of(reason, switches))
    label = clean_line(reason.event or "").rstrip(".")
    if label and switches.ram_facts:
        lines.append(f"The game is paused because {label}.")
    if reason.milestone and switches.ram_facts:
        lines.append("You just reached an important point in the game.")
    if escalated:
        return " ".join(lines)
    if reason.interval:
        since = "the start" if reason.first else "you last looked back"
        lines.append(f"{reason.turns} turns went by since {since}.")
    if reason.area and switches.loop_detection:
        lines.append(
            f"For the last {reason.area} turns you have met almost nothing new: no new ground, person or text. "
            "The idea behind what you are trying may be wrong."
        )
        if reason.untried and switches.exploration_map:
            lines.append(_untried_of(reason, switches))
    if not lines:
        lines.append("This is a pause to look back at what happened.")
    return " ".join(lines)


# The rules' own example texts sent back as the model's (WP8.59): Ornith 9B held the side goal "Try the green door
# next to the bakery" in two games (Nov 30 and Dec 13, 2026; T217 to T246 in one), a door no place of its game has.

@lru_cache(maxsize=1)
def example_texts() -> tuple[str, ...]:
    """Every goal, side goal, entry text, note, place note and step of the examples in the rules (a turn's and a
    reflection's), read from the rules themselves."""
    rules = [rules_text(notes, knowledge=not notes, side_goals=not notes, place_notes=not notes, intent=not notes)
             for notes in (True, False)]
    rules += [reflection_rules_text(side_goals=True, place_notes=True, review=review) for review in (True, False)]
    found: list[str] = []
    for line in "\n".join(rules).split("\n"):
        if not line.startswith('{"'):
            continue
        data = json.loads(line)
        step = data.get("step") or {}
        found += [*data.get("goals", ()), *data.get("side_goals", ()), *(e["text"] for e in data.get("remember", ())),
                  *(t for t in (data.get("note"), data.get("place_note"), step.get("do")) if t)]
    return tuple(dict.fromkeys(found))


def without_examples(parsed: Any) -> tuple[Any, list[str], str | None]:
    """``parsed`` (a ``ParsedReply`` or ``ParsedReflection``) without the goals, side goals, entries, notes and step
    that are word for word an example of the rules, what was left out, and the sentence that tells the model (None
    when nothing was). A list that held nothing else counts as not sent, so the list held stays."""
    def is_example(text: str | None) -> bool:
        return bool(text) and any(same_words(strip_goal_tags(text), e) for e in example_texts())

    out: list[str] = []
    changes: dict[str, Any] = {}
    for name in ("goals", "side_goals"):
        held = getattr(parsed, name)
        if held and any(is_example(g) for g in held):
            out += [g for g in held if is_example(g)]
            changes[name] = tuple(g for g in held if not is_example(g)) or None
    if any(is_example(w.text) for w in parsed.remember):
        out += [w.text for w in parsed.remember if is_example(w.text)]
        changes["remember"] = tuple(w for w in parsed.remember if not is_example(w.text))
    for name in ("note", "place_note"):
        if is_example(getattr(parsed, name, None)):
            out.append(getattr(parsed, name))
            changes[name] = None
    if parsed.step is not None and is_example(parsed.step.do):
        out.append(parsed.step.do)
        changes["step"] = None
    if not out:
        return parsed, [], None
    quoted = _and_list([f'"{clean_line(t)}"' for t in dict.fromkeys(out)])
    many = len(dict.fromkeys(out)) > 1
    return (replace(parsed, **changes), out,
            f"{quoted} {'are examples' if many else 'is an example'} from the rules, not something in your game, so "
            f"{'they were' if many else 'it was'} not kept.")


_ABSENT_BUTTON = re.compile(r"\b[LR](?:(?:\s+or\s+|\s+and\s+|\s*[/+]\s*)[LR])?[\s-]+button", re.IGNORECASE)
_ABSENT_BUTTON_LINE = "(There is no L or R button here: you have only A, B, UP, DOWN, LEFT, RIGHT, START and SELECT.)"


def _note_absent_buttons(parts: list[tuple[str, str]], *names: str) -> None:
    """Under the first section of ``names`` (in that order) whose game text names the L or R button, say once
    that the harness has none (WP8.59): FireRed's bedroom notice says "If you're confused, ask for HELP! Press the L
    or R Button!", and Qwen3.5 9B held "Clear the sign at (11,1) by pressing L or R" from T16 to T300, with 82
    replies refused and 26 turns skipped (Dec 13, 2026)."""
    for name in names:
        for i, (part, text) in enumerate(parts):
            if part == name and _ABSENT_BUTTON.search(text):
                parts[i] = (part, f"{text}\n{_ABSENT_BUTTON_LINE}")
                return


def _transcript_block(turn: TranscriptTurn, switches: HelpConfig, text_tokens: int) -> str:
    if turn.skipped:
        head = f"Turn {turn.turn}: {skipped_turn_text(turn.skip_reason, history=True)}"
    else:
        entry = HistoryEntry(turn.turn, tuple(turn.requested), tuple(turn.executed), turn.stop_event, turn.feedback)
        head = _history_line(entry, switches.action_feedback)
    lines = [head]
    if switches.dialog_text:
        before = clean_line(turn.dialog or "")
        if before:
            lines.append(f"  Text on screen before: {before}")
        seen = _cut_visibly(_flat_text(turn.seen_text), text_tokens)
        if seen and not turn.skipped:
            lines.append(f"  Text shown while pressing: {seen}")
    return "\n".join(lines)


def _transcript_text(
    transcript: Sequence[TranscriptTurn], switches: HelpConfig, budget_tokens: int, text_tokens: int
) -> str:
    """The turns, oldest first, keeping the newest that fit the budget. The
    newest turn is always kept (cut if it alone is over the budget)."""
    blocks = [_transcript_block(t, switches, text_tokens) for t in transcript]
    kept: list[str] = []
    used = 0
    for block in reversed(blocks):
        cost = estimate_tokens(block + "\n")
        if kept and used + cost > budget_tokens:
            break
        if not kept and cost > budget_tokens:
            block = block[: max(budget_tokens * 4 - 3, 1)].rstrip() + "..."
            cost = budget_tokens
        kept.append(block)
        used += cost
    kept.reverse()
    left_out = len(blocks) - len(kept)
    if left_out:
        kept.insert(0, f"({left_out} earlier turn{'s' if left_out != 1 else ''} left out.)")
    return "\n".join(kept)


FOLD_PERIODS = (1, 2, 3)
"""``_folded_transcript`` folds runs that repeat a cycle of this many turns."""


def _turn_key(block: str, turn: int) -> str:
    """A transcript block without its turn number, so that two turns that went the same way compare equal."""
    prefix = f"Turn {turn}: "
    return block[len(prefix):] if block.startswith(prefix) else block


def _fold_runs(keys: Sequence[str]) -> list[tuple[int, int, int]]:
    """Cut ``keys`` into pieces ``(start, length, period)``: a piece with a period repeats the cycle of
    its first ``period`` keys at least twice over (period 1: at least three equal keys); other keys are
    pieces of their own with period 0. The longest run wins; on a tie the shorter period."""
    pieces: list[tuple[int, int, int]] = []
    i, n = 0, len(keys)
    while i < n:
        best_len, best_p = 0, 0
        for p in FOLD_PERIODS:
            j = i + p
            while j < n and keys[j] == keys[j - p]:
                j += 1
            length = j - i
            if length >= max(2 * p, 3) and length > best_len:
                best_len, best_p = length, p
        if best_p:
            pieces.append((i, best_len, best_p))
            i += best_len
        else:
            pieces.append((i, 1, 0))
            i += 1
    return pieces


def _folded_transcript(
    transcript: Sequence[TranscriptTurn], switches: HelpConfig, budget_tokens: int, text_tokens: int
) -> str:
    """The turns, oldest first, with runs that repeat folded into one line and the cycle's turns:
    "Turns 135 to 156 (22 turns) went round these 2 turns again and again:". The newest pieces that fit
    the budget are kept and the turns left out are counted."""
    blocks = [_transcript_block(t, switches, text_tokens) for t in transcript]
    keys = [_turn_key(b, t.turn) for b, t in zip(blocks, transcript)]
    pieces: list[tuple[int, str]] = []  # (turns in the piece, text)
    for start, length, period in _fold_runs(keys):
        if period == 0:
            pieces.append((1, blocks[start]))
            continue
        first, last = transcript[start].turn, transcript[start + length - 1].turn
        if period == 1:
            head = f"Turns {first} to {last} ({length} turns) all went the same way:"
        else:
            head = f"Turns {first} to {last} ({length} turns) went round these {period} turns again and again:"
        cycle = "\n".join("  " + keys[start + k].replace("\n", "\n  ") for k in range(period))
        pieces.append((length, f"{head}\n{cycle}"))
    kept: list[str] = []
    used = 0
    covered = 0
    for count, text in reversed(pieces):
        cost = estimate_tokens(text + "\n")
        if kept and used + cost > budget_tokens:
            break
        if not kept and cost > budget_tokens:
            text = text[: max(budget_tokens * 4 - 3, 1)].rstrip() + "..."
            cost = budget_tokens
        kept.append(text)
        used += cost
        covered += count
    kept.reverse()
    left_out = len(blocks) - covered
    if left_out:
        kept.insert(0, f"({left_out} earlier turn{'s' if left_out != 1 else ''} not shown.)")
    return "\n".join(kept)


_REFLECTION_TASK_ESCALATION = (
    "Answer these in your reasoning, in this order, one short sentence each. "
    "1. What did you repeat, and what happened each time? "
    "2. Is the goal you were following still worth it? If it is finished or was a mistake, send it in \"done\". "
    "3. What will you do differently, and what do you expect to see? Write it in \"next\". "
    "4. Send \"goals\" only if your goals change."
)
_REFLECTION_TASK_ESCALATION_NO_GOALS = (
    "Answer these in your reasoning, in this order, one short sentence each. "
    "1. What did you repeat, and what happened each time? "
    "2. What were you trying to do, and is it still worth it? "
    "3. What will you do differently, and what do you expect to see? Write it in \"next\". "
    "4. Write your goals in \"goals\"."
)

_REFLECTION_TASK = (
    "What did you learn in these turns that will still be true 100 turns from now? Keep that in your memory, "
    "and update your goals. Write what you saw happen or were told, and give a guess the basis \"guess\". "
    "Fix or delete any entry that turned out to be wrong. If nothing needs to change, send an empty \"remember\" list."
)
_REFLECTION_TASK_GUESSES = (
    f" Look at \"{GUESSES_TITLE}\": if these turns confirmed a guess, write it again with the basis \"saw\" or "
    "\"told\"; if they showed it wrong, correct it or delete it."
)
_REFLECTION_TASK_GOALS = (
    " Then look at each of your goals: is it finished, still wanted, or does it no longer make sense? "
    "Send the finished ones and the ones that no longer make sense in \"done\"."
)
_REFLECTION_TASK_REVIEW_HEAD = (
    "What did you learn in these turns that will still be true 100 turns from now? Keep that in your memory. "
    "Write what you saw happen or were told, and give a guess the basis \"guess\". "
    "Fix or delete any entry that turned out to be wrong. If nothing needs to change, send an empty \"remember\" list."
)
_REFLECTION_TASK_ESCALATION_REVIEW = (
    "Answer these in your reasoning, in this order, one short sentence each. "
    "1. What did you repeat, and what happened each time? "
    "2. Is the goal you were following still worth it? "
    "3. What will you do differently, and what do you expect to see? Write it in \"next\"."
)
_REVIEW_TASK = (
    " Then give {which} above its verdict in \"review\": \"keep\" (with \"because\"), \"done\" or \"drop\". "
    "Every one needs a verdict; one left without is asked about again. To add a new goal, send it in \"goals\"."
)
_REVIEW_TASK_LIMIT_DROP = (
    " {names} {is_are} at the limit: answer \"done\" or \"drop\" for {it_them}; \"keep\" is not accepted."
)
_REVIEW_TASK_LIMIT = (
    " {names} {is_are} at the limit: {keep_it} only with \"next\" in {its_their} item, saying what you will do "
    "differently."
)


def _review_task(knowledge: KnowledgeBase, ctx: GoalReviewContext, side_goals: bool) -> str:
    targets = knowledge.review_targets(side_goals)
    has_side = any(kind == SIDE for kind, _, _ in targets)
    which = "every goal and side goal" if has_side else "every goal"
    text = _REVIEW_TASK.format(which=which)
    limited = [_review_label_text(kind, label) for kind, label, goal in targets
               if knowledge.at_review_limit(kind, goal, ctx.limit, ctx.progressed, ctx.now, ctx.min_turns)]
    if limited and ctx.limit_mode == "drop":
        many = len(limited) > 1
        text += _REVIEW_TASK_LIMIT_DROP.format(names=_and_list(limited), is_are="are" if many else "is",
                                               it_them="each" if many else "it")
    elif limited:
        many = len(limited) > 1
        text += _REVIEW_TASK_LIMIT.format(names=_and_list(limited), is_are="are" if many else "is",
                                          keep_it="keep one" if many else "keep it",
                                          its_their="its")
    return text


_REFLECTION_TASK_PLACE = (
    " Something lasting about the place you are in goes in \"place_note\"; send \"drop_place_notes\" with the "
    "numbers of your notes on this place that turned out wrong."
)


def build_reflection_prompt(
    config: Config,
    adapter_text: str,
    observation: Observation,
    knowledge: KnowledgeBase,
    transcript: Sequence[TranscriptTurn],
    reason: ReflectionReason,
    turn: int | None = None,
    goal_notes: Mapping[str, str] | None = None,
    place_spots: Mapping[str, str] | None = None,
    review: GoalReviewContext | None = None,
    tips: Sequence[Tip] | None = None,
    game_knowledge: str | None = None,
    step_text: str | None = None,
    claims: ClaimChecker | None = None,
    progress: Mapping[str, Any] | None = None,
) -> Prompt:
    """The reflection call's prompt. ``claims`` (WP8.38, WP8.41): the loop's checker, as in ``build_prompt``:
    the claims of the goals (also in the review), side goals, entries and place notes shown are found and
    logged in it, and their lines shown only under ``claim_check``; ``prompt.memory_names`` applies here too.
    ``game_knowledge`` is shown as in ``build_prompt`` (WP8.33). ``step_text``
    (``intent.StepKeeper.reflection_text``) is shown after the goals only under ``intent``, as in ``build_prompt``.
    ``goal_notes`` and ``Observation.events_text`` are shown as in
    ``build_prompt`` (``goal_check``, ``event_log``). ``observation`` is the game as it is now
    (after the turn the reflection follows). No image is sent. ``turn`` is the turn the reflection
    follows: each goal then says how long ago it was written (``goal_stamp_text`` with ``age``).
    ``transcript`` is the turns to recount: since the last reflection, or for an escalation
    (``reason.escalation`` under ``loop_detection``) the turns of the stretch, shown folded.

    Under ``goal_review`` (WP8.17) with a goal or side goal to review, the goals and side goals are one
    section of labelled blocks (``_review_lines``, with ``review``: the limit, whether there was progress
    since the last review, when something new was last met) and the task asks for a verdict on each
    (``_review_task``); the rules describe ``review`` and ``goals`` that only add. Without a goal to
    review, or with the switch off, the prompt is what it was before the switch."""
    switches = config.help
    review_on = switches.goal_review and switches.knowledge_base and bool(knowledge.review_targets(switches.side_goals))
    if review_on and review is None:
        review = GoalReviewContext(limit=config.prompt.goal_review_keeps, min_turns=config.prompt.goal_review_turns, limit_mode=config.prompt.goal_review_limit)
    system = reflection_rules_text(
        adapter_text, side_goals=switches.side_goals, facts=switches.ram_facts, place_notes=switches.place_notes,
        next_field=switches.loop_detection, review=review_on, limit_mode=review.limit_mode if review_on else "plan",
        character=bool(character_section(config, knowledge)),
        intent=bool(getattr(switches, "intent", False)) and switches.knowledge_base,
    )

    escalated = reason.escalation is not None and switches.loop_detection
    has_goals = bool(knowledge.goals or (switches.side_goals and knowledge.side_goals))
    body: list[tuple[str, str]] = [
        ("reason", _section("Why the game is paused", _reason_text(reason, switches)))
    ]
    if escalated:
        happened = _folded_transcript(
            transcript, switches, config.prompt.reflection_transcript_tokens, config.prompt.history_text_tokens
        )
        n = len(transcript)
        title = f"Your last {n} turns, oldest first" if n > 1 else ("Your last turn" if n == 1 else "Your last turns")
    else:
        happened = _transcript_text(
            transcript, switches, config.prompt.reflection_transcript_tokens, config.prompt.history_text_tokens
        )
        title = "What happened since you last looked back, oldest first"
    body.append(("transcript", _section(title, happened or NONE_MARKER)))
    context_parts = [happened]
    entries_shown: list[str] = []
    if switches.ram_facts:
        facts = observation.facts_text.strip()
        body.append(("facts", _section("Facts", facts or NONE_MARKER)))
        context_parts.append(facts)
    if switches.dialog_text:
        dialog = _trim_block(observation.dialog_text)
        body.append(("dialog", _section("Dialog", dialog or NONE_MARKER)))
        context_parts.append(dialog)
        _note_absent_buttons(body, "dialog", "transcript")
    body += tips_section(config, tips, observation.location)
    body += character_section(config, knowledge)
    if switches.event_log and switches.ram_facts and (observation.events_text or "").strip():
        body.append(("events", _section(EVENTS_TITLE, observation.events_text.strip("\n"))))
    if switches.asked_line and switches.ram_facts and (observation.asked_text or "").strip():
        body.append(("asked", _section(ASKED_TITLE, observation.asked_text.strip("\n"))))
    body += game_knowledge_section(config, game_knowledge)
    notes = goal_notes if switches.goal_check and switches.ram_facts else None
    if claims is not None:
        claims.show = bool(getattr(switches, "claim_check", False) and switches.knowledge_base and switches.ram_facts)
        claims.person_show = bool(getattr(switches, "person_check", False) and switches.knowledge_base
                                  and switches.ram_facts)
        claims.person_quote = bool(switches.dialog_text)
    review_lines = (_review_lines(knowledge, review, switches, turn, config.prompt.goal_stale_turns, notes, claims)
                    if review_on else None)
    body += _knowledge_sections(knowledge, "\n".join(context_parts), config.prompt.reflection_knowledge_tokens, (), "What you know", unmatched=True,
                                side_goals=switches.side_goals, show_place=switches.ram_facts, now=turn,
                                stale_turns=config.prompt.goal_stale_turns, ages=True,
                                goal_notes=notes, review_lines=review_lines, claims=claims,
                                memory_names=config.prompt.memory_names, entries_shown=entries_shown)
    if getattr(switches, "intent", False) and switches.knowledge_base and step_text and step_text.strip():
        _insert_after(body, "goals", ("step", _section(STEP_TITLE, clean_line(step_text))))
    _insert_progress(body, config, progress)       # WP8.60, as in build_prompt
    if switches.place_notes:
        body.append(_place_notes_section(knowledge, observation.location, claims,
                                         place_spots if switches.goal_check and switches.ram_facts else None))
    if review_on:
        task = _REFLECTION_TASK_ESCALATION_REVIEW if escalated else _REFLECTION_TASK_REVIEW_HEAD
        task += _review_task(knowledge, review, switches.side_goals)
        if not escalated and any(name == "guesses" for name, _ in body):
            task += _REFLECTION_TASK_GUESSES
        if not escalated and switches.place_notes:
            task += _REFLECTION_TASK_PLACE
    elif escalated:  # built for the loop: no generic "what did you learn"
        task = _REFLECTION_TASK_ESCALATION if knowledge.goals else _REFLECTION_TASK_ESCALATION_NO_GOALS
    else:
        task = _REFLECTION_TASK
        if has_goals:
            task += _REFLECTION_TASK_GOALS
        if any(name == "guesses" for name, _ in body):
            task += _REFLECTION_TASK_GUESSES
        if switches.place_notes:
            task += _REFLECTION_TASK_PLACE
    if character_section(config, knowledge):   # help.character: one line, last
        task += REFLECTION_TASK_CHARACTER if knowledge.character is not None else REFLECTION_TASK_NO_CHARACTER
    body.append(("task", _section("What to do now", task)))

    user_text = "\n\n".join(text for _, text in body)
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": [{"type": "text", "text": user_text}]},
    ]
    text = "=== SYSTEM ===\n" + system + "\n\n=== USER ===\n" + user_text + "\n"
    return Prompt(messages=messages, text=text, image_png=None, sections=(("rules", system), *body),
                  entries_shown=tuple(entries_shown))


# --------------------------------------------------------------------------
# The goal ladder (switch goal_ladder, WP8.18)
# --------------------------------------------------------------------------

LADDER_SYSTEM = (
    "You are playing a game. It is paused for one short question about one of your goals. Read what is "
    "shown, answer the question truthfully from it, and reply with one JSON object and nothing else."
)

LADDER_RUNGS = ("which", "done", "blocked", "step", "too_early", "worded", "unreal", "plan")
"""The ladder's questions in order (rung 0 to 7)."""


@dataclass(frozen=True)
class LadderQuestion:
    """One rung's question, as ``ladder_question`` words it."""

    rung: int
    name: str
    """One of ``LADDER_RUNGS``."""
    kind: str
    """How it is answered (``reply.LADDER_KINDS``)."""
    choices: int
    """The numbered items an answer may name (``pick``, ``number``)."""
    title: str | None
    """The title of the evidence section, None when there is none."""
    lines: tuple[str, ...]
    """The evidence section's lines, as shown (numbered when an answer names one)."""
    question: str
    answer: str
    """The answer's form, exactly as the model is asked to send it."""


def _q(goal: str) -> str:
    return f'"{goal}"'


def ladder_question(
    rung: int, goal: str, evidence: Sequence[str] = (), *, goals: Sequence[str] = (), extra: Sequence[str] = (),
) -> LadderQuestion:
    """The question of ``rung`` about ``goal``. ``evidence``: the items shown (rung 0: the goals to choose
    from; 1: what happened since; 2: what stopped the player or came back the same; 5: names; 6: where the
    goal came from; 7: what was done most), ``extra`` lines after them (rung 5: what is at the goal's
    coordinates). Rungs 1 and 2 add "0: ..." for none."""
    name = LADDER_RUNGS[rung]
    items = [clean_line(e) for e in evidence if e and clean_line(e)]
    numbered = [f"{i}: {e}" for i, e in enumerate(items, start=1)]
    yes_no = '{"answer": "yes"} or {"answer": "no"}'
    if name == "which":
        return LadderQuestion(rung, name, "pick", len(items), "Goals you have held a long time", tuple(numbered),
                              "Which of these goals were you working on in your last turns?",
                              f'{{"answer": <a number from 1 to {len(items)}>}}')
    if name == "done":
        return LadderQuestion(rung, name, "number", len(items), "What happened in the game since you wrote it",
                              (*numbered, "0: none of these finished it"),
                              f"Did one of these finish the goal {_q(goal)}? If one did, answer with its number. "
                              "If none did, answer 0.",
                              f'{{"answer": <a number from 0 to {len(items)}>}}')
    if name == "blocked":
        return LadderQuestion(rung, name, "number", len(items),
                              "What stopped you or came back the same, here and where the goal is",
                              (*numbered, "0: none of these"),
                              f"Is one of these what keeps you from finishing {_q(goal)}? If one is, answer with "
                              "its number. If none is, answer 0.",
                              f'{{"answer": <a number from 0 to {len(items)}>}}')
    if name == "step":
        return LadderQuestion(rung, name, "yes_text", 0, None, (),
                              f"Is there something you must do before you can finish {_q(goal)}, that is not one "
                              "of your goals yet?",
                              '{"answer": "no"} or {"answer": "yes", "text": "<that step, in one short sentence>"}')
    if name == "too_early":
        return LadderQuestion(rung, name, "yes_no", 0, None, (),
                              f"Is it too early for {_q(goal)}: can it only be done after something else has "
                              "happened in the game?", yes_no)
    if name == "worded":
        return LadderQuestion(rung, name, "yes_text", 0, "Names the game has shown you",
                              tuple(f"- {e}" for e in [*items, *[clean_line(x) for x in extra if x]]),
                              f"Is {_q(goal)} worded wrong: does it call a place, a person or a thing by a name the "
                              "game does not use for it, or put it in the wrong place?",
                              '{"answer": "no"} or {"answer": "yes", "text": "<the goal in the game\'s own words>"}')
    if name == "unreal":
        return LadderQuestion(rung, name, "yes_no", 0, "Where this goal came from", tuple(items),
                              f"Did you make {_q(goal)} up yourself, with nothing in the game asking or telling you "
                              "to do it?", yes_no)
    if name == "plan":
        return LadderQuestion(rung, name, "text", 0, "What you did most in your last turns" if items else None,
                              tuple(f"- {e}" for e in items),
                              f"You said none of these questions applies to {_q(goal)}. Then what will you do "
                              "differently now?",
                              '{"answer": "<what you will do differently, in one sentence>"}')
    raise ValueError(f"unknown ladder rung {rung!r}")


def ladder_goal_line(goal: str, stamp: GoalStamp | None, turn: int) -> str:
    """The goal in question, with when and where it was written: ``"X". You wrote it on turn 69 (181 turns
    ago), while in Pallet Town.``"""
    if stamp is None:
        return f"{_q(goal)}."
    where = f", while in {stamp.place}" if stamp.place else ""
    return f"{_q(goal)}. You wrote it on turn {stamp.turn} ({_turns_ago(turn - stamp.turn)}){where}."


def ladder_origin_lines(stamp: GoalStamp | None, turn: int) -> list[str]:
    """The evidence of the "not real?" question: where and when the goal was written and the game's text
    the model was shown on that turn (``GoalStamp.seen``)."""
    lines = []
    if stamp is not None:
        where = f", while in {stamp.place}" if stamp.place else ""
        lines.append(f"You wrote it on turn {stamp.turn} ({_turns_ago(turn - stamp.turn)}){where}.")
    if stamp is not None and stamp.seen:
        lines.append(f'The game\'s text you were shown on that turn: "{stamp.seen}"')
    else:
        lines.append("No game text was on screen when you wrote it.")
    return lines


def ladder_prompt(
    question: LadderQuestion, *, location: str | None, knowledge: KnowledgeBase, goal: str, turn: int,
) -> tuple[list[dict[str, Any]], str]:
    """The messages of one ladder call and the same as plain text for the log. A small prompt, text only:
    where the player is, the goals (with their tags), the goal in question with its age and where it was
    written, the evidence, the question and the exact answers allowed."""
    goal_lines = _stamped_goal_lines(knowledge, True, turn, 0)
    parts = [_section("Where you are", clean_line(location or "") or NONE_MARKER),
             _section("Your goals", "\n".join(goal_lines) or NONE_MARKER)]
    if question.name != "which":
        parts.append(_section("The goal in question", ladder_goal_line(goal, knowledge.goal_stamp(goal), turn)))
    if question.title:
        parts.append(_section(question.title, "\n".join(question.lines) or NONE_MARKER))
    parts.append(_section("Question", question.question))
    parts.append(_section("Answer", f"Reply with only this JSON object: {question.answer}"))
    user = "\n\n".join(parts)
    messages = [{"role": "system", "content": LADDER_SYSTEM}, {"role": "user", "content": user}]
    return messages, "=== SYSTEM ===\n" + LADDER_SYSTEM + "\n\n=== USER ===\n" + user + "\n"


def ladder_retry_text(question: LadderQuestion, problem: str) -> str:
    """The one retry of a ladder question: what was wrong, and the answer's form again."""
    return f"Your answer could not be used: {problem}. Reply with only this JSON object: {question.answer}"


def ladder_repeats_lines(actions: Sequence[tuple[str, int]], turns: int) -> list[str]:
    """``You sent "UP x3" on 7 of the last 30 turns.`` for each action list sent twice or more (the
    escalation's counts, or the loop's own over the last turns), most first."""
    return [f'You sent "{a}" on {n} of the last {turns} turns.' for a, n in actions if n >= 2]
