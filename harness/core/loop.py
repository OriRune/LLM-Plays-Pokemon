"""The turn loop: one trial of one scenario, from start state to pass, budget or stop.

Each turn follows the spec's seven steps:

1. observe (facts and screenshot);
2. the feedback line for the last action is already in hand from ``act``;
3. check milestones and the stuck detector;
4. build the prompt and call the model;
5. validate the reply, retrying once on an invalid one, then skip the turn;
6. execute the presses through the adapter, which settles and stops early;
7. log the turn.

The loop knows nothing about the game. It checks no help switch to decide what
the model is shown: the prompt builder does that, and everything is logged
whatever the switches say. Three switches reach past the prompt:
``auto_advance_text``, which the loop hands to ``Adapter.act`` (see ``_turn``),
and ``knowledge_base`` and ``reflection``, which decide whether the loop keeps
a knowledge base and makes reflection calls. What the model is shown of the
knowledge base is still decided in the prompt builder.
Text that went by during the last act (``ActResult.seen_text``) is carried to
the next prompt the same way the feedback line is.
``ActResult.blocked_note`` (what stood in the way of a blocked move) is the one
text the loop adds to the feedback itself, in ``_with_blocked_note``: only when
``action_feedback`` and ``tile_grid`` are both on, to the feedback shown and to
the history entry; the record keeps the adapter's line and the note in
``extra["blocked_note"]`` whatever the switches say.
``ActResult.clue_note`` (WP8.39: earlier texts that share a rare word with the text of what blocks the way)
is added after the feedback shown on the next turn only under ``clues``, and never to the history entry;
``ActResult.clues`` is logged as ``extra["clues"]`` (with the line and ``shown_to_model``) whatever it says.
The explore action (``explore_action``, WP7.33): ``harness.core.stuck.ExploreWindow`` decides the turns it
is offered: a turn whose prompt shows a stuck notice (``status.nudge`` or an escalation) and the next
``prompt.explore_turns`` model turns; an explore that walked (``ActResult.explore["used"]``) closes the
window until the next notice. On an offered turn ``build_prompt`` gets ``explore_offer`` (the turns left
after it; the Notice section then names the action) and the reply schema names the item; the reply is
parsed with explore items whenever the switch is on, and ``Adapter.act`` gets ``explore=`` True or False.
An explore sent outside the window is a valid reply: the adapter presses nothing for it (stop event
``explore_unavailable``) and the feedback shown adds ``EXPLORE_UNAVAILABLE_TEXT`` (the record keeps the
adapter's line). Each model turn logs ``extra["explore"]``: ``offered``, ``turns_left``, ``opened`` (this
turn opened a window), ``sent``, ``used``, and from the act ``outcome``, ``target``, ``kind`` and ``walk``
(``ActResult.explore``). The window is saved in ``.loop.json`` (``explore``) and kept by a resume with
memory; ``TrialResult.stuck["explore_windows"]`` counts the windows opened.

A claim's test (``claim_test``, WP8.43): ``harness.core.stuck.ClaimTestWindow`` keeps the stall windows as the
explore action's do. On a notice turn of a window with no offer yet, the loop asks the adapter's optional
``claim_test_offer`` about each negative route claim of the knowledge base in turn (``claims.candidates_for_test``:
goals, side goals, notes on this place, entries last written first) that was not offered in the last
``prompt.claim_test_cooldown`` turns, and opens one offer for the first it names something to test for. The
offer (``claims.claim_test_offer_text``) ends the Notice section on that turn and the next
``prompt.claim_test_turns`` turns the player is free to walk on, the reply schema names ``{"test": 1}`` only
then, and ``Adapter.act`` gets the offer's target as ``claim_test=`` (False when none is open). A test that
walked and was stopped on the way (a battle) leaves the offer open and the feedback says so; one that got as
far as it could closes it. What it showed (``ActResult.claim_test["verdict"]``) is added to that claim's line
as "Tested on turn N: ..." for the cooldown's turns (``ClaimChecker.verdicts``). Logged as
``extra["claim_test"]``; the window is kept in ``.loop.json`` (``claim_test``) by a resume with memory.

A journey (``journey``, WP8.47; ``harness.core.journey.JourneyKeeper``): a go_to that crossed an exit toward a
place and has not arrived opens one, from ``ActResult.journey``. Computed in every run and logged on every model
turn as ``extra["journey"]`` (``open``, ``to``, ``left``, ``next``, ``turn``, ``since``, ``shown``, ``quiet``,
``held_notice``, and ``after``: what the act changed; ``would_hold`` before WP7.89 in a run without the switch). Under
the switch the prompt shows the journey line before the goals on every turn the player is free to walk (after
a crossing too). While an exit toward it was crossed within ``stuck.journey_quiet_turns`` model turns the stuck detector
is told the turn is quiet (no area notice, no escalation; ``TrialResult.stuck["journey_held"]`` counts the turns
that held one): under the switch only until WP7.89, in every run since (item 118, the user's decision of Dec 14,
2026: GPT-6.1 Terra's go_to trips across many maps met 12 area notices and escalations in T27247 to 27610 with no
journey line on, each starting a goal menu that could swap the goal; ``stuck.journey_quiet_turns = 0`` turns it off). Kept in ``.loop.json`` (``journey``, only while open) by a resume with memory; a checkpoint load
ends it.
The walk reminder (``harness.core.stuck.WalkReminder``: blocked on 3 of the model's last 5
played turns, at most every 5 turns) is passed to ``build_prompt`` as ``blocked_turns``, which
shows it only with ``pathfinder`` and ``loop_detection`` on; a firing is logged in
``extra["walk_reminder"]`` (``blocked``, ``of``, ``shown``) and the ones shown are counted in
``TrialResult.stuck["walk_reminders"]``.

Knowledge base (``knowledge_base``). A valid reply's ``goals`` and ``remember``
are applied to the trial's ``KnowledgeBase`` (``knowledge.json``) before the
presses run; its ``recall`` names are shown in full on the next turn. What the
model should hear about its writes (a refusal because the store is full, a
text that was cut, a name it cannot recall) is passed to the next prompt as a
notice on the feedback line. Every change is logged in the turn record under
``extra["knowledge"]`` with the old and the new text. A write that is a copy of the running
status in the facts shown on that turn (``prompt.knowledge_restate_share``, only under ``ram_facts``) is
refused, logged as a ``refused`` change with its share, and the model is told on its next
turn. With ``place_notes`` a reply's ``place_note`` (and a reflection's ``drop_place_notes``)
goes to the notes on ``Observation.location``; those changes are logged the same way and,
with the place, under the same key. The knowledge base is
not touched by an operator's checkpoint load: what was learned stays learned.
A copy is saved beside each checkpoint for the record only. Each entry written or rewritten is
stamped with ``Observation.location`` of the turn (an opaque label to the loop), which the prompt shows
beside the entry under ``ram_facts``. A refused rewrite of an entry that exists tells the model that
the old text is still in its memory and that writing the name with an empty text removes it.

Goal upkeep (WP8.16). Goals are stamped like entries (the knowledge base keeps the stamp of the write
that first brought a goal in). A reply's or a reflection's ``done`` takes goals off for good (list
changes with ``reason`` ``done``); a ``done_problem`` is told like the other dropped fields. The loop
passes ``build_prompt`` the turn (for the goals' ages), ``place_changed`` (``Observation.location``
differs from the one the previous model turn began in; not after an operator's checkpoint load) and
``area_notice``; the reflection prompt gets the turn it follows. ``extra["place_changed"]`` and
``extra["stale_goals"]`` (goals ``prompt.goal_stale_turns`` old or more) are logged whatever the
switches say. A walk item that also carried a button was played as the walk and then the press;
``extra["actions_split"]`` lists those items' numbers.

A turn skipped because no reply could be used is worded for its cause (``reply.skipped_turn_text``: a
server that did not answer, a reply that was not JSON alone, any other reason code) in the feedback,
and the turn goes into the history and the reflection's account with the same words. A reply of more
than ``MAX_PRESSES_PER_TURN`` presses is not invalid: ``parse_reply`` keeps the leading whole actions that
fit, the turn plays those (``record.actions``), ``record.presses_requested`` keeps what was asked,
``extra["presses_cut"]`` is ``{"asked", "used"}`` and the next feedback line says so; replay compares
``used``.

Thinking (WP3.9). Every call in ``extra["model_calls"]`` (and a reflection's) says the thinking level
asked for (``thinking_level``), why (``thinking_reason``), whether it was cut and how much it thought
(``thinking_tokens``, ``thinking_tokens_estimated``). A call that asked for thinking and ran out
before answering (the client's ``thinking_cut`` from ``model.thinking_max_tokens``, or ``max_tokens``
reached with thinking and no reply text, or with thinking that came to the cap or left the reply less
than its own cap: ``_thinking_ran_long``) is not given the "keep the reasoning short" retry: the one
retry goes with thinking off (``thinking_reason`` ``retry_after_cut``), the same seed the retry always
has, and ``THINKING_CUT_RETRY`` as its message. The cut attempt is in ``attempts`` with reason
``thinking_cut`` and its partial thinking, and ``extra["thinking_cut"]`` lists each cut (attempt, by,
tokens). A call that did not ask for thinking keeps the old wording. With ``thinking_on_demand``
(help that acts on the model's behalf: it decides how the model is called, never what it is shown)
play calls ask for thinking off, except on a turn whose prompt shows a stuck notice (``record.nudge``
under ``loop_detection``) or after a model turn skipped for an invalid reply (not a server failure, not
a thinking cut); reflections as ``model.thinking_reflections`` says; story calls never. Without it the
loop passes no level and every call asks for ``model.thinking``, as before.

Tips (WP8.29): the loop keeps a ``TipBook`` of the config's tips (under ``help.tips``) and the operator's
(operator kinds ``tip``, ``tip_edit``, ``tip_on``, ``tip_off``, ``tip_remove``; ``TIP_KINDS``). Each prompt shows
the tips that are on and whose places hold the player (``Observation.location``), the operator's whatever
``help.tips`` says; reflections show them too. An operator tip with ``turns`` counts the model turns that showed
it (not a prompt the server never answered) and ends after that many (interventions.jsonl ``tip_ended``,
``extra["tips_ended"]``). Each turn record has ``extra["tips_shown"]`` while the book holds any tip. Every
operator change makes the trial assisted; the book is kept in each checkpoint's ``.loop.json`` (``tips``) once
the operator has changed it, carried by a resume with memory (logged again, so that trial is assisted too),
and set back to the config's tips by a ``checkpoint_load``. The observer's ``tips`` event (and ``turn_start``'s
``tips``) carries the book for the watch window.

Operator hints are shown in ``prompt.hint_turns`` of the model's prompts (``_ActiveHint``): the turn a
hint is given on as it was, later turns with the label "(hint given on turn N)", newest last; a prompt the
server never answered does not count a show (``extra["hints_uncounted"]``), and each turn's list is in
``extra["hints_shown"]``. The hints still being shown are in each checkpoint's ``.loop.json`` (``hints``)
and a resume with memory carries them (logged as given again, so the trial counts as assisted); an
operator's checkpoint load drops them.

Commentary (``commentary``). A valid reply's ``comment`` is the model's own remark
for people watching. It is cut to ``prompt.comment_tokens`` (the model is told on
its next turn, as for a cut knowledge entry), kept in the turn's history entry (the prompt shows it
back only with ``prompt.comments_in_history``, off by default since WP4.10, or under ``character``; see
``config.comments_in_history``), sent to the observer with the ``reply`` event, and
logged in the turn record under ``extra["comment"]`` (``text``, ``cut``, the
``original`` when cut, and ``problem`` when a comment that was not text was
dropped). A comment can never cost a turn its presses: it is only ever cut or
dropped. The unmodified reply is in ``reply_raw`` as always. A comment with the same words as the
previous turn's (``memory.same_words``) stays in the log, flagged (``extra["comment"]["repeated"]``,
``same_as_turn``); the history shows "(the same comment as turn N)" in its place and the observer's
``reply`` event carries ``comment`` None and ``comment_repeat`` instead.

Character (``character``, needs ``commentary`` and ``knowledge_base``; WP8.21). Before the first model turn of a
trial whose knowledge base holds no character sheet (a fresh game, or a resume whose memory has none), right after
that turn's ``observe`` and before its prompt is built, the loop asks the model once to write one
(``harness.core.character.write_sheet``): its own seed (``call_seed(trial_seed, turn, CHARACTER_SEED_OFFSET +
attempt)``), its own token cap (``[character] max_tokens``), the picture of that observation under ``screenshot``,
thinking off under ``thinking_on_demand``, no streaming callback, one retry, never ending the trial. The sheet is
kept in the knowledge base, so checkpoints and resumes carry it. The call is logged in full in the trial's
``character.jsonl`` and in that turn's ``extra["character_sheet"]``, the sheet as a ``character`` change in its
``extra["knowledge"]``, and the observer is told (``character_call``, then ``character`` or ``character_failed``).
It reads nothing more from the adapter and presses nothing: a model whose replies do not depend on the prompt
plays the same presses with the same seeds with the switch on or off. Under the switch the comment is cut to
``[character] comment_tokens`` in place of ``prompt.comment_tokens``, and a ``character`` in a turn's reply is
left out with a notice. Since WP8.22 the comment is optional (``extra["comment_missing"]`` still marks a reply
without one): after ``[character] quiet_turns`` answered turns in a row with none, the next turn's result line
ends with ``COMMENT_INVITE`` (``extra["comment_invite"]``, the count), once, and the count starts again. A comment
that rewords one of the ``REWORDED_WINDOW`` before it (``memory.is_rewording``, an exact repeat included) is
flagged ``extra["comment"]["reworded"]`` (that turn) and the next turn says so (``COMMENT_REWORDED``); one that
opens with the same word as the last (``opening_word``) is flagged ``same_opener`` and told (``SAME_OPENER``). An
act that ended on a moment (``ActResult.moment``, an adapter's phrase; logged as ``extra["moment"]`` whatever the
switches say) asks for a comment on the next turn (``MOMENT_ASK`` on its result line; ``extra["moment_asked"]``),
and a reply on that turn without one is told so the turn after (``MOMENT_MISSED``; ``extra["moment_missed"]``). Each kept
comment is stored by the place it was made in (``KnowledgeBase.note_said``, ``Observation.location`` of its
turn), so checkpoints and resumes carry them; "What you said here before" (``prompt.said_here``) shows some, and
those shown are logged as ``extra["said_here"]``. With ``[character] min_gap`` (WP8.23; Haiku and Gemma 26B had
commented on 50 of 50 turns although the field asked for comments at moments only) a comment fewer than that
many turns after the last one shown, on a turn that is no moment the loop can see (``_comment_held_by_gap``), is
held: logged in ``extra["comment"]`` with ``held`` (the turn of the last one shown), but not sent to the observer
as a comment, not shown back in the recent turns, not kept by place and not checked for rewording; the model is
not told. ``[character] monologue`` (Dec 15, 2026; ``harness.core.monologue``) sets how much it talks: the default
``moments`` is all of the above; at ``low``, ``high`` or ``always`` the adapter's ``ActResult.moments`` (kinds, logged as
``extra["moments"]`` whatever the switches say) decide, when the next prompt is built (``_monologue_ask``), whether it
asks, with the observation's change of place, episode and novelty for ``always``'s plain turns; ``moment`` is then only
logged, ``low`` gives no quiet invitation, ``always`` holds nothing by ``min_gap`` and only logs a missed ask. A sheet's ``Name:`` line is dropped (the game names the
player): logged as ``name_dropped`` in ``extra["character_sheet"]`` and ``character.jsonl``. A reflection may send ``character``, the whole new sheet: it is applied as a ``character`` change (old
and new text) in the reflection's changes, written to ``character.jsonl``, and the observer gets ``character``
with ``by`` ``reflection``. ``turn_start``'s ``knowledge`` carries the sheet as ``character``. With the story on,
the story prompt names the sheet's voice (``write_entry(..., character=...)``).

Reflection (``reflection``). After a turn in which the adapter set
``ActResult.reflect``, a milestone was reached, ``prompt.reflection_interval``
turns passed without a reflection, or the stuck detector's area notice fired on it (only with
``loop_detection`` on, since that switch is what lets the model see the notice), the loop makes one extra model call with no
image and no buttons that may only update the goals and entries. It runs at
the start of the NEXT turn, right after that turn's ``observe``, so it sees
the game as the turn left it without any extra call to the adapter (reading
facts can step the emulator, and a replay must not differ). The record of the
turn it follows is therefore held back and written just after the reflection,
with the reflection under ``extra["reflection"]`` and its latency and tokens
added to that turn's totals: still one record per turn, in order. If the
trial ends first (pass, budget, stop, error) the held record is written with
the reflection marked as skipped; if the operator loads a checkpoint in
between, the reflection is skipped too, since the game it would describe is
gone. A failed reflection never changes the turn. The transcript a reflection recounts is the turns
since the last reflection that got a valid reply (the loop keeps the latest turns, ``_TRANSCRIPT_KEEP``).

Escalation (WP4.9). The stuck detector's ``escalation`` event (notices ignored: see
``harness.core.stuck``) is the rethink the loop performs; level 2's flat "rethink" signal is logged and
nothing else. On an escalation turn ``build_prompt`` gets the ``Escalation`` and shows
``prompt.escalation_text`` in place of the nudge (under ``loop_detection``), with the untried text as on an
area-notice turn; ``kept_goals`` is true when the goals are the same list as at the previous escalation
of the series. The text is ``record.nudge`` (as the nudge is on other turns) and, with the counts,
``kept_goals`` and whether it was shown, ``extra["escalation"]``, whatever the switches say. With
``reflection`` and ``loop_detection`` on it starts a reflection (trigger ``escalation``, in place of the
area notice's) built for the loop: it recounts the turns of the stretch (``Escalation.turns``), folded, and
its own seed is the usual ``call_seed(trial_seed, turn, REFLECTION_SEED_OFFSET + attempt)``. The loop
never changes a goal itself: the model answers with ``done`` and ``goals``.

The mirror and ``next`` (WP4.10). The detector is given each turn's ``result``: the adapter's result line
of the previous turn's act (``ActResult.feedback``; None after a skipped turn), from which an escalation
says what the repeated actions produced (``Escalation.repeats``). Under ``knowledge_base`` a reply's
``next`` (and a reflection's) is kept in the knowledge base (``KnowledgeBase.set_next``, a change of kind
``next``; a reply's counts from its own turn, a reflection's from the turn after it). At an escalation
numbered 2 or more the loop passes the prompt the ``next`` written since the previous escalation of the
series (``plan``), or ``plan_missing`` when none was; both go into ``extra["escalation"]`` (``plan``,
``plan_missing``) and to the escalation's reflection. ``kept_goals`` is still logged, no longer said.

Goal review (``goal_review``, WP8.17). A reflection with a goal or side goal to review asks for a verdict on
each (``build_reflection_prompt`` with a ``GoalReviewContext``: ``prompt.goal_review_keeps``, whether the
stretch since the last reflection with a valid reply had progress, a milestone or new things met on at
least ``prompt.goal_review_new_share`` of its turns with a novelty set, and the detector's turns since
something new). ``memory.resolve_review`` matches the reply's ``review`` to the goals; an item of the old
``done`` that names a goal left without a verdict is its ``done``. When goals are left without a usable
verdict, the one retry a reflection has becomes a follow-up that asks for those goals only
(``prompt.review_retry_text``; the first answer is an attempt with ``invalid_reason`` ``review_incomplete``
and everything else in it is applied); a goal still unanswered is kept as ``unreviewed`` and the model is
told so on its next turn. The full retry of a whole reflection cost as much as the follow-up's prompt and
risked losing the goals and writes the first answer carried. Everything is in ``extra["reflection"]
["review"]`` (``targets``, ``at_limit``, ``progressed``, ``stretch``, ``verdicts``, ``unreviewed``,
``followup``, ``stray``, ``ignored_goals``, ...), and the list changes have ``reason`` ``review``. With
``prompt.goal_review_limit`` ``plan`` the harness takes no goal off by itself: at the limit it refuses a
``keep`` without a new plan, which is a refused answer, not a changed list. With ``drop`` a ``keep`` at the
limit is no answer; a goal at the limit still without ``done`` or ``drop`` after the follow-up is ``forced``:
set aside by the harness (list changes with ``reason`` ``review_limit``, ``review["forced"]``), the model is
told on its next turn (``prompt.forced_aside_text``), and neither it nor a rewording is taken back until
progress: a milestone (cleared at once, ``extra["review_forced_cleared"]``) or a review whose stretch counts
as progress (``review["forced_cleared"]``).

Goal ladder (``goal_ladder``, WP8.18). Where a reflection would be started by an area notice or an
escalation (its trigger holds ``area`` or ``escalation``) and a goal qualifies (``ladder_candidates``: at
least ``prompt.ladder_min_age`` turns old by its stamp, not asked about in the last ``prompt.ladder_gap``
turns; never the model's copy of a pinned goal), the ladder (``run_ladder``) runs in place of that reflection;
the other triggers of the same pause (a battle's end, a milestone, the interval) still get their
reflection, after it. With no goal that qualifies the reflection runs as before. Each rung is one short
call with thinking off (``prompt.ladder_max_tokens``), its own seed (``call_seed(trial_seed, turn,
LADDER_SEED_OFFSET + 2 * rung + attempt)``, so no play seed changes) and a small text prompt
(``prompt.ladder_prompt``); an invalid reply is asked once more, then the rung counts as "no" (0) and is
logged ``unanswered``. The rungs, stopping at the first that changes something: 0 which goal (two or more
qualify), 1 done already (the adapter's ``goal_evidence`` events since it was written: a number takes it
off for good, ``ladder_done``; skipped with none), 2 blocked (its ``blocks``: a number makes it wait), 3 a
step missing (yes: the sentence becomes the first goal), 4 too early (yes: it waits), 5 worded wrong (its
``names`` and the adapter's ``spot_of``; yes: the sentence replaces the wording, stamp and records kept), 6
not real (only with ``prompt.ladder_unreal``, off by default, and only for a goal whose text record
exists: where and when it was written and the game's text then, ``GoalStamp.seen``, kept with every goal
written under the switch; yes: set aside and forced off, ``SetAside.why`` ``ladder``), 7 what will you do
differently (the repeated actions: the escalation's counts, or the turns' own over
``stuck.area_turns``; the sentence is the model's ``next``). A goal that comes to rung 7 for the
``prompt.ladder_limit``-th time with the same progress mark is made to wait without that question
(``ladder_limit``). Waiting goals (``KnowledgeBase.waiting``) come back when the progress mark
(``Observation.story_mark``, else the milestones) changes, at the start of a turn (``extra
["waiting_woken"]``), except a goal waiting for a block the adapter's evidence still lists
(``WaitingGoal.block``, ``_block_holds``: it goes on waiting under the new mark), and the goals forced off by rung 6 are then cleared too; a reply cannot take a
waiting goal back. Everything is in the record of the turn the ladder follows, ``extra["ladder"]``
(``goal``, ``candidates``, ``age``, per rung the evidence, the prompt, the raw replies, the answer, how it
was checked and what came of it; ``outcome``, ``changes``, ``notice``); the model is told on its next turn
(``notice``); the observer gets ``ladder_call`` and ``ladder``. Under the switch each turn's record has
``extra["story_mark"]``.

Goal menu (``goal_menu``, WP8.28; the user's decision of Dec 4, 2026, after the probe
``tools/probe_goal_menu.py``). Where the ladder would run (a reflection an area notice or an escalation
starts; the switches exclude each other), the oldest goal stamped at least ``prompt.menu_min_age`` turns
before (``oldest_goal``; never the model's copy of a pinned goal) gets one closed question first, when no menu
was asked in the last ``prompt.menu_gap`` turns (``_menu_turn``, kept in ``.loop.json`` as
``goal_menu.last`` so a resume keeps the gap). The options are (a) keep it, up to ``prompt.menu_candidates``
goals made only from texts the prompt of the turn the notice was shown on held (the adapter's optional
``goal_candidates`` over that turn's target line, asked line and untried list, each candidate keeping the
exact string it was made from; ``harness.core.goal_menu.choose_candidates`` drops one whose string is not
in that prompt, one with no way, and one a goal, side goal, pinned goal or earlier candidate already
says), then write your own. The stall sentence (``goal_menu.stall_sentence``) comes from the goal's stamp
and the turns this trial has logged (``_menu_log``: each turn's goal notes and ``extra.stuck.novel``). One
call, text only, thinking off, ``prompt.menu_max_tokens``, its own seed (``call_seed(trial_seed, turn,
GOAL_MENU_SEED_OFFSET)``, so no play seed changes); the reply is read leniently (``goal_menu.parse_pick``)
and is not asked again. A pick of a candidate or one's own text makes it the first goal and sets the old
goal aside (``KnowledgeBase.menu_replace``, changes with ``reason`` ``menu``); the model is told on its next
turn (``goal_menu.chosen_text``) and the reflection of the area notice or escalation is not run (the other
triggers of the same pause still get theirs). Keep, an unusable reply, a server failure, a refused pick, no
goal old enough, the gap or no candidate: the reflection runs as without the switch, and nothing is said.
Everything is in the record of the turn the menu follows, ``extra["goal_menu"]`` (``offered``, ``trigger``,
``goal``, ``stall``, ``candidates`` with their sources, ``dropped``, ``menu``, ``prompt``, ``raw``, ``pick``,
``picked``, ``text``, ``changes``, ``notice``, ``reflection_skipped``; ``why_not`` when no menu was asked:
``too_young``, ``gap``, ``no_candidates``; ``invalid_reason`` for an unusable reply, ``error`` for a server
failure, ``refused`` for a pick the knowledge base refused); the observer gets ``menu_call`` and ``menu``.

Goals and side goals new to a list are stamped with ``about``: the adapter's optional ``place_of(text)``
(found with ``getattr``; a failure or a missing method gives None), the place their text points at.

Story (``[story] enabled``, ``run --story``). For people reading the run afterwards, not for the model:
every turn record the loop logs is also shown to a ``StoryKeeper`` (``harness.core.story``), which cuts
the turns into stretches (``story.interval_turns`` turns, or a milestone). Between turns (after the
turn's record and its ``turn_end`` event, before the interval checkpoint) a closed stretch gets one
model call, with its own seed (``call_seed(trial_seed, last_turn, STORY_SEED_OFFSET + attempt)``) and
its own token cap, and without the streaming callback; the entry goes to ``story.md`` and
``story.jsonl`` with the call's prompt, raw reply, tokens and time (the turn records and their numbers
are not touched), and the observer is told (``story_call``, ``story``, ``story_failed``). The call
reads nothing from the adapter and presses nothing, so a trial with the story on plays exactly like one
with it off. A failed or unusable call is logged and skipped, the stretch's turns going into the next
entry; it never ends a trial and is not counted in ``model_calls``. At the end of a trial that
was not stopped or errored the turns still open get a last entry when there are at least
``harness.core.story.MIN_FINAL_TURNS`` (5) of them. Each checkpoint has a ``.story.json`` sidecar (the entries so far and the
turns not yet in an entry) that a resumed run with its memory starts from.

Recaps of earlier play (WP8.34, ``harness.core.recap``). Every record ``_log`` writes is also fed to a
``RecapKeeper``, in every run: it cuts stretches as the story does (``prompt.recap_turns``, and at a
milestone) and builds the harness's recap of each when its last record is logged, from the records and the
adapter's optional pure ``recap_points(record, state)``. The recaps built since the last record go into the
next turn record's ``extra["recap"]`` (``built``, ``shown``, ``source``), whatever the switches say. Under
``help.recap`` the prompt shows the last ``prompt.recap_entries`` after the goals ("What you did earlier");
with ``prompt.recap_source`` model the recap shown is the model's (``_recap_step``, between turns: the story
call in its recap style, the story's seeds, thinking off under thinking on demand), the harness's when that
call fails. A checkpoint load forgets the adapter's previous reading (``RecapKeeper.reset_points``) and keeps
the recaps. Each checkpoint has a ``.recap.json`` sidecar (recaps, open turns, the points state) that a
resumed run with its memory starts from; with ``--fresh-memory`` they start empty.

The operator console (``Operator``). Before every turn the loop applies what a person
asked for through the trial's ``operator/`` folder, in order: pause, resume or step,
presses of their own (written as a turn with no model call, intervention ``manual``),
the goals, a hint, an adapter command, a checkpoint load. While paused it waits there,
sleeping, never stepping the emulator. ``run_trial(start_paused=True)`` starts paused.

Checkpoints. Every ``run.checkpoint_interval`` turns (``turn_<n>.state``), at each
milestone (``milestone_<name>.state``) and on the operator's request
(``manual_<n>.state``, see ``Operator``) the loop asks the adapter for a checkpoint and
writes beside it ``.loop.json`` (turn, frames, the stuck detector's state, the state
file's SHA-1 and the adapter's ``save_info()`` when it has one), a copy of the knowledge
base (``.knowledge.json``) and a copy of the notes (``.notes.md``). At the end of every
turn it also rewrites ``latest.state`` with the same sidecars (written under a temporary
name and renamed into place), so a run that is stopped, killed or crashes can be resumed
having lost at most the turn in progress. Writing a checkpoint never steps the emulator.
With ``run.event_checkpoints`` on (WP5.9, ``harness/core/eventsaves.py``) it also saves
``event_<n>_<labels>.state`` at moments a later test could start from (the adapter's optional
``save_moments`` and the stalls of the stuck detector), never inside a battle, and appends one line per
checkpoint to ``checkpoints/index.jsonl``.

Resuming (``resume``). A trial can start from a checkpoint instead of a scenario's
start state: the adapter loads it (``Adapter.resume`` when the adapter has one, else
``load_checkpoint``), no idle frames are added, the frame count continues from the
checkpoint's, and turns are numbered on from it (a checkpoint after turn 200 gives a
first turn of 201; the budget counts turns played in this trial). Milestones reached
before the checkpoint are never reported again. The knowledge base and the notes are
whatever the trial folder holds when the loop starts (the runner copies them in, or
not); the history and the stuck detector always start empty.

Pass and fail (WP5.4). After the start or the resume the loop hands the adapter the scenario's
``watched()`` names (``watch_scenario``: trial conditions such as a battle won, which an adapter
judges only when asked). At the end of each turn a fail milestone reached (``Scenario.fail_milestones``,
such as a lost battle) ends the trial as ``failed``, checked before the pass milestone.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import time
from collections import deque
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Protocol, Sequence

from harness.core.config import Config, StoryConfig
from harness.core.cut_prompts import PromptWatch
from harness.core.interfaces import MAX_PRESSES_PER_TURN, Action, ActResult, Adapter, Button, Observation, Press, Scenario, WalkAround
from harness.core.interfaces import Explore
from harness.core.memory import (
    MAX_GOALS, History, HistoryEntry, KnowledgeBase, NextPlan, Notes, TranscriptTurn, aside_text, cut_text,
    is_rewording, same_words,
)
from harness.core.operator import quit_waiting, read_commands, write_status
from harness.core.model_client import ModelError, ModelResponse
from harness.core.prompt import (
    ReflectionReason, build_prompt, build_reflection_prompt, escalation_text, shown_every_turn, shown_facts,
    with_matchup,
)
from harness.core.prompt import EXPLORE_UNAVAILABLE_TEXT, without_examples
from harness.core.reply import (
    InvalidReply,
    ParsedReply,
    action_json,
    actions_text,
    parse_reflection,
    parse_reply,
    presses_cut_text,
    recall_cut_text,
    reflection_schema,
    reply_schema,
    retry_message,
    retry_reflection_message,
    skip_reason,
    skipped_turn_text,
)
from harness.core.runlog import Attempt, Intervention, TrialLog, TurnRecord, now_iso
from harness.core.saves import (
    KNOWLEDGE_SUFFIX,
    LOOP_SUFFIX,
    NOTES_SUFFIX,
    SaveError,
    file_sha1,
    move_checkpoint,
    newest_checkpoint,
    read_checkpoint,
    write_save,
)
from harness.core.intent import StepKeeper
from harness.core.eventsaves import STALL, EventSaver, moment_from
from harness.core.interfaces import SaveMoment
from harness.core.journey import JourneyKeeper
from harness.core.recap import RECAP_SUFFIX, Recap, RecapKeeper, allowed_views, recap_section_lines, screen_stretch
from harness.core.claims import ClaimChecker
# The claim's test (WP8.43), imported apart so that the lists above stay as they were.
from harness.core.claims import TEST_AGAIN_TEXT, TEST_UNAVAILABLE_TEXT, candidates_for_test, claim_test_offer_text
from harness.core.claims import claim_identity  # WP8.49
from harness.core.interfaces import ClaimTest
from harness.core.stuck import ClaimTestWindow
from harness.core.story import STORY_SEED_OFFSET, STORY_SUFFIX, StoryEntry, StoryKeeper, Stretch, write_entry
# The character sheet (WP8.21), likewise.
from harness.core.character import CHARACTER_SEED_OFFSET, append_log as _character_log, write_sheet
from harness.core.prompt import upscale_png as _upscale_png
from harness.core.stuck import AREA, ESCALATION, Escalation, ExploreWindow, StuckDetector, StuckStatus, WalkReminder
# Goal review (WP8.17), imported apart so that the lists above stay as they were.
from harness.core.memory import GOAL, Verdict, match_goal, resolve_review
from harness.core.prompt import GoalReviewContext, forced_aside_text, review_retry_text
from harness.core.reply import parse_review_reply
# Goal ladder (WP8.18), likewise.
from harness.core.memory import Change, KnowledgeBase as _KB
from harness.core.prompt import (LadderQuestion, ladder_origin_lines, ladder_prompt, ladder_question,
                                 ladder_repeats_lines, ladder_retry_text)
from harness.core.reply import parse_ladder_answer
# Goal menu (WP8.28), likewise.
from harness.core.tips import TipBook, TipEntry, operator_tip, place_matches, split_ref, tip_ref
from harness.core.clues import ClueIndex, match as clue_match
from harness.core.goal_menu import (GOAL_MENU_SEED_OFFSET, BadPick, Candidate, chase_news, choose_candidates,
                                    chosen_text, game_texts,
                                    held_goals, logged_novelty, menu_letters, menu_option, menu_prompt, parse_pick,
                                    stall_sentence)
# Goal tie (WP8.46), likewise.
from harness.core.prompt import GOAL_TIE_OWN, GOAL_TIE_PINNED, shown_goal_tie
from harness.core.prompt import shown_catch_facts   # WP8.53
from harness.core.prompt import progress_sections   # WP8.60
from harness.core.prompt import obstacle_section    # WP7.90
from harness.core.said_pressed import SaidVsPressed   # WP8.54
from harness.core import monologue as _monologue   # [character] monologue (Dec 15, 2026)

# A trial ends with an error after this many turns in a row where the model
# server could not be reached or answered with an error.
MAX_CONSECUTIVE_MODEL_ERRORS = 5

# With model.outage_wait_s set, a failed play call is tried again after a wait that
# starts here and doubles up to the cap.
OUTAGE_FIRST_WAIT_S = 10.0
OUTAGE_MAX_WAIT_S = 60.0

HINT_FILE = "hint.txt"
LOAD_CHECKPOINT_FILE = "load_checkpoint.txt"
SAVE_REQUEST_FILE = "save.txt"
NEEDS_HELP_FILE = "NEEDS_HELP"
PAUSE_POLL_S = 0.1
"""While paused, the loop looks at the operator folder this often (a wall-clock wait that never steps the emulator)."""

# Reflection calls take seeds call_seed(trial_seed, turn, REFLECTION_SEED_OFFSET + attempt),
# so they never share a seed with the turn's own calls (attempts 0 and 1).
REFLECTION_SEED_OFFSET = 100

# Goal ladder calls take seeds call_seed(trial_seed, turn, LADDER_SEED_OFFSET + 2 * rung + attempt).
LADDER_SEED_OFFSET = 300

# The goal menu's call takes the seed call_seed(trial_seed, turn, GOAL_MENU_SEED_OFFSET) (500; harness.core.goal_menu).

MENU_LOG_TURNS = 1000
"""Under ``goal_menu``: turns whose goal notes and novelty the loop keeps for the stall sentence."""

# With help.character: the notice after a valid reply that sent no comment. Not used since WP8.22, when the
# comment became optional (the user's wish of Dec 3, 2026); kept for older tests and logs.
COMMENT_MISSING = 'You sent no "comment": write one every turn, in your character\'s voice.'

# With help.character (WP8.22): the invitation after [character] quiet_turns answered turns with no comment.
COMMENT_INVITE = ('You have not made a comment for {n} turns. If something caught your eye, or your plans changed, '
                  'the people watching would like to hear it in "comment".')

# With help.character (WP8.22): a comment that says much the same as one of the last few.
COMMENT_REWORDED = ('Your comment said much the same as your comment of turn {turn}. Say something new, or say '
                    'nothing until there is something new.')

REWORDED_WINDOW = 3
"""Under help.character a comment is compared with this many comments before it (``memory.is_rewording``)."""

# With help.character (WP8.22): the act ended on a moment worth a comment (``ActResult.moment``, the adapter's phrase).
MOMENT_ASK = ('A moment worth a comment: {moment}. Say in "comment", in your own voice, what you make of it: what '
              'was said or what just happened, how it is going, or what you will do.')

# ...and the next turn's reply had no comment.
MOMENT_MISSED = 'You made no comment after {moment}. At such a moment, say something in "comment".'

# With help.character (WP8.22, the bot_chat persona findings): a comment that opens with the same word as the last.
SAME_OPENER = ('Your comment opened with "{word}", like your last one. Open each comment in a different way.')

OPENER_ARTICLES = frozenset({"a", "an", "the"})
"""Opening words ``SAME_OPENER`` never flags: on the Dec 3, 2026 logs 4 of Haiku's 10 pairs were these."""

# Turns kept for the reflection transcript at most; the prompt keeps fewer.
_TRANSCRIPT_KEEP = 500


class Model(Protocol):
    """What the loop needs from a model client. ``max_tokens`` replaces the
    configured output cap for one call (the reflection call has its own). ``thinking``
    replaces ``model.thinking`` for one call; the loop passes it only when it decides the
    level itself (``thinking_on_demand``, or the retry after a thinking cut), so a model
    without the keyword works as before when neither happens."""

    def complete(
        self, messages: Sequence[Any], *, seed: int, schema: Any = None, max_tokens: int | None = None,
        thinking: str | None = None,
    ) -> ModelResponse: ...


#: The retry message after a call whose thinking ran too long (stopped by ``model.thinking_max_tokens``,
#: or run into ``max_tokens`` with no reply text): the retry is made with thinking off.
THINKING_CUT_RETRY = "Your thinking ran too long and was stopped before you answered. Answer now with only the JSON object."


class _NoThinking:
    """A model whose calls never think: story calls under ``thinking_on_demand``."""

    def __init__(self, model: Model):
        self.model = model

    def complete(self, messages: Sequence[Any], **kwargs: Any) -> ModelResponse:
        return self.model.complete(messages, **{**kwargs, "thinking": "off"})


@dataclass(frozen=True)
class Command:
    """One operator command (see ``Operator``). ``detail`` is the command's text; for a
    ``checkpoint_load`` it is the full path of the checkpoint."""

    kind: str  # one of harness.core.operator.KINDS, or "unknown"
    detail: str


class Operator:
    """The operator console: commands from a person through files in the trial's ``operator/`` folder.

    File protocol (details in ``harness.core.operator``). Commands are queued as one file each in
    ``operator/inbox/``, written under a dot name and renamed into place, named so that they sort in
    the order they were made. The loop is the only reader: it takes them in name order and removes
    each file as it reads it, before applying it, so a command is never applied twice and never lost
    while the run is alive. The watch window and ``python -m harness operator`` write the queue. For
    a shell, ``operator/<kind>.txt`` is one command too (``hint.txt``, ``goals.txt``, ``command.txt``,
    ``press.txt``, ``pause.txt``, ``resume.txt``, ``step.txt``, ``release.txt``, and
    ``load_checkpoint.txt``); the loop claims such a file by renaming it into the queue.

    When commands are applied. The loop reads the queue at every turn boundary (before the next
    turn's observation) and, while paused, every ``PAUSE_POLL_S`` seconds. Commands are applied in
    queue order. What each does:

    - ``pause``: hold before the next turn. Waiting never steps the emulator; it still notices a stop
      request (Ctrl-C) and every other command. Pausing alone does not make a trial assisted.
    - ``resume``: play on. ``step`` (while paused): play exactly one model turn, then hold again.
    - ``press`` (text: button names): a manual turn. Each button is one ``adapter.act([Press(b)],
      auto_advance_text=False)``. A press while the run is not paused pauses it first. The presses
      of one burst (up to 12, the cap of a model turn) make ONE turn record with no model call:
      intervention kind ``manual``, ``actions`` the buttons, ``executed``/``stop_event``/``feedback``
      of the last press, and per press ``extra["manual"]`` (button, executed, stop_event, feedback,
      frames, seen_text, settle_capped, act_details). A burst ends at 12 presses or at any other
      command (``release`` ends one and does nothing else); the record takes the next turn number
      and counts against the budget. The model's next prompt has a history line saying a human
      pressed the buttons, and the stuck detector is told (``intervene("manual")``).
    - ``hint`` (text): added, labelled, to the next model prompt (several are joined).
    - ``goals`` (one goal per line, at most 5): replaces the knowledge base's goals, logged with old
      and new in ``extra["knowledge"]["changes"]`` (marked ``"by": "operator"``) of the next record;
      the next prompt says the goals were changed by a human. Without the knowledge base the
      command is refused (logged in ``extra["operator"]``, not an intervention).
    - ``command`` (one line): passed to ``adapter.operator_command(text)`` when the adapter has it;
      the lines it returns, or the ``ValueError`` message of a refusal, are logged. ``replay``
      calls it again at the same point.
    - ``checkpoint_load`` (a checkpoint file name in ``checkpoints/``): loads it and clears the
      history.
    - ``cards`` (WP8.36): the adapter's info cards (``inspect_cards``) go to the observer as ``cards``; reads
      only. Cards are also sent, unasked, each time the loop starts holding and after a look-around.
    - ``inspect_start``, ``inspect_press`` (buttons), ``inspect_end`` (WP8.36, looking around): the run holds
      and the adapter takes a ``snapshot()``; each press is one ``act`` into that game (no auto-advance), with
      no turn record, no frames counted, no history line and nothing in any prompt; ``inspect_end``, or any
      command but these, ``cards`` and ``pause`` (also a save, a resume, a step, Ctrl-C and the trial's end),
      calls ``adapter.restore`` first, which loads the snapshot and checks it. Logged in
      ``interventions.jsonl`` as ``inspect`` (presses, why it ended, the checks) when every check matched,
      which does not make the trial assisted (the user's decision), else as ``inspect_unrestored``, which does;
      listed in the next record's ``extra["operator"]``. ``replay`` skips it: the trial's game is unchanged.

    Every command applied is listed, in order, in ``extra["operator"]`` of the next turn record,
    and ``hint``, ``goals``, ``command``, ``checkpoint_load`` and ``manual`` are logged in
    ``interventions.jsonl`` and make the trial assisted. ``status.json`` says whether the loop is
    holding and which turn comes next.

    - ``save.txt``: at the end of the turn being played (or at once while paused) the loop writes
      a checkpoint ``manual_<turn>.state``; when the file holds a name, also a named save of it
      (``harness.core.saves``). The file is removed and the save is logged in
      ``interventions.jsonl`` as kind ``save``. A save does not help the model, so it does not
      make the trial assisted.
    """

    def __init__(self, trial: TrialLog):
        self.dir = trial.turns_path.parent / "operator"
        self.dir.mkdir(parents=True, exist_ok=True)
        self._checkpoints = trial.checkpoints_dir

    def poll(self) -> list[Command]:
        """Every command queued since the last poll, oldest first."""
        commands: list[Command] = []
        for c in read_commands(self.dir):
            if c.kind == "checkpoint_load":
                name = c.text.strip()
                if name:
                    commands.append(Command("checkpoint_load", str(self._checkpoints / Path(name).name)))
            elif c.kind == "hint":
                if c.text.strip():
                    commands.append(Command("hint", c.text.strip()))
            else:
                commands.append(Command(c.kind, c.text))
        return commands

    def status(self, status: dict[str, Any]) -> None:
        try:
            write_status(self.dir, status)
        except OSError:
            pass

    def take_save(self) -> str | None:
        """None when no save was asked for, else the save name asked for ("" for none)."""
        path = self.dir / SAVE_REQUEST_FILE
        claimed = self.dir / f".{SAVE_REQUEST_FILE}.claimed"
        try:
            os.replace(path, claimed)  # claimed whole: a request written after this is the next one
            text = claimed.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        claimed.unlink(missing_ok=True)
        return " ".join(text.split())

    def ask_for_help(self, turn: int, reason: str) -> None:
        (self.dir / NEEDS_HELP_FILE).write_text(f"turn {turn}: {reason}\n", encoding="utf-8")
        print(f"[harness] trial needs help at turn {turn}: {reason} (write {self.dir / HINT_FILE})", file=sys.stderr)

    def clear_help(self) -> None:
        (self.dir / NEEDS_HELP_FILE).unlink(missing_ok=True)


@dataclass
class TrialResult:
    passed: bool
    end_reason: str  # passed | failed | budget | error | stopped
    turns: int
    milestones: dict[str, int] = field(default_factory=dict)
    error: str | None = None
    skipped_turns: int = 0
    invalid_replies: int = 0
    model_calls: int = 0
    stuck: dict[str, Any] = field(default_factory=dict)
    reflections: int = 0
    """Reflection calls that produced a valid reply. Not counted in ``model_calls``
    or ``invalid_replies``, which describe the turns' own calls."""
    reflection_failures: int = 0
    """Reflections skipped after two invalid replies or a server error."""
    first_turn: int = 1
    """The number of the first turn: 1, or one more than the checkpoint a resumed trial started from.
    ``turns`` counts the turns played in this trial."""
    milestones_before: list[str] = field(default_factory=list)
    """Milestones already reached in the checkpoint a resumed trial started from."""
    story_entries: int = 0
    """Story entries written (``story`` switch in the config's ``[story]`` section). Not part of the turns' numbers."""
    story_failures: int = 0
    """Story calls that failed; the turns they covered went into the next entry."""
    stopped_because: str | None = None
    """With ``stopped``: why, when the harness itself stopped the trial (the run's spending limit, WP8.63; cut prompts, WP8.64)."""


@dataclass
class _ActiveHint:
    """An operator's hint on its way through the ``prompt.hint_turns`` prompts that show it."""

    turn: int
    """The turn the hint was first shown on (the turn it was given on, as the model is told)."""
    text: str
    shown: int = 0
    """Prompts it was shown in that the model answered (a prompt the server never answered does not count)."""
    inherited: bool = False
    """Carried in from a checkpoint a trial was resumed from, and not yet shown in this trial."""
    turns: int | None = None
    """How many prompts show it, when the operator set it (a ``turns: N`` line); None: ``prompt.hint_turns``."""
    places: tuple[str, ...] = ()
    """Where it is shown (a ``places:`` line, matched as a tip's places are); empty: everywhere. A prompt in
    another place does not show it and still counts toward its turns, so it ends at the same time (WP8.62)."""

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"turn": self.turn, "text": self.text, "shown": self.shown}
        if self.turns is not None:
            out["turns"] = self.turns
        if self.places:
            out["places"] = list(self.places)
        return out

    def here(self, location: str | None) -> bool:
        return not self.places or any(place_matches(p, location) for p in self.places)

    def limit(self, default: int) -> int:
        return default if self.turns is None else self.turns


def hint_text_and_turns(text: str) -> tuple[str, int | None]:
    """An operator's hint and the count of prompts it asked to be shown in: a line ``turns: N`` (any case,
    N at least 1) sets it and is not part of the hint; every other line is the hint, joined with spaces.
    Without such a line, or with one that is not a whole number of at least 1, the count is None (then
    ``prompt.hint_turns``) and a line that does not parse stays in the text."""
    words: list[str] = []
    turns: int | None = None
    for line in (text or "").splitlines():
        key, sep, rest = line.partition(":")
        if sep and key.strip().lower() == "turns" and rest.strip().isdigit() and int(rest.strip()) >= 1:
            turns = int(rest.strip())
        elif line.strip():
            words.append(line.strip())
    return " ".join(" ".join(words).split()), turns


def hint_places(text: str) -> tuple[str, tuple[str, ...]]:
    """An operator's hint without its ``places: A, B`` lines, and the places they name (WP8.62): the hint is
    shown only there. Coordinates start again in every place: on Dec 13, 2026 a coach's "walk_to [3,2]", meant
    for the stairs of Victory Road 1F, was followed on 2F, where (3,2) is another tile."""
    words: list[str] = []
    places: list[str] = []
    for line in (text or "").splitlines():
        key, sep, rest = line.partition(":")
        if sep and key.strip().lower() == "places" and rest.strip(" ,"):
            places += [" ".join(p.split()) for p in rest.split(",") if p.strip()]
        else:
            words.append(line)
    return "\n".join(words), tuple(dict.fromkeys(places))


@dataclass(frozen=True)
class ResumeFrom:
    """Start a trial from a checkpoint instead of the scenario's start state (see the module docstring)."""

    checkpoint: Path
    """The state file (in a resumed run, the copy in the trial's ``start/`` folder)."""
    turn: int
    """The last turn played before the checkpoint; the trial's first turn is one more."""
    frames: int = 0
    """The frame count at the checkpoint; the trial's count continues from it."""
    keep_memory: bool = True
    """Keep the adapter's own memory saved with the checkpoint (exploration memory)."""
    restore: Callable[[Any], None] | None = None
    """Set only by a faithful continuation (``harness.core.continuation``, WP5.11): called with the loop once
    the checkpoint and what an ordinary resume keeps are loaded, to put back what it leaves out. None, as in
    every other resume, changes nothing."""


def start_from_checkpoint(adapter: Adapter, path: Path, *, keep_memory: bool = True) -> list[str]:
    """Load ``path`` into ``adapter`` as the start of a new trial and return the milestones
    already reached in it. Uses the adapter's ``resume(path, keep_memory=...)`` when it has
    one (it latches those milestones as at the start, so ``milestones()`` is then empty);
    otherwise ``load_checkpoint``, and the milestones it reports at once are the ones
    already reached."""
    resume = getattr(adapter, "resume", None)
    if callable(resume):
        return list(resume(Path(path), keep_memory=keep_memory))
    adapter.load_checkpoint(Path(path))
    return list(adapter.milestones())


def watch_scenario(adapter: Adapter, scenario: Scenario) -> None:
    """Ask the adapter to judge the scenario's trial conditions (``Scenario.watched``), right
    after ``start`` or a resume; nothing when it has no ``watch_milestones`` or nothing is named."""
    watch = getattr(adapter, "watch_milestones", None)
    names = scenario.watched()
    if callable(watch) and names:
        watch(list(names))


def call_seed(trial_seed: int, turn: int, attempt: int) -> int:
    """The sampling seed for one model call: fixed by trial, turn and attempt, so a
    trial replays exactly, yet no two calls in a trial share a seed."""
    return (trial_seed * 1_000_003 + turn * 7 + attempt) % (2**31)


def walk_around_for(config: Config) -> WalkAround | None:
    """What ``Adapter.act`` is given for the ``walk_around`` switch: None when it is off (the
    keyword is then not passed at all), else the ``[walk]`` numbers."""
    if not config.help.walk_around:
        return None
    return WalkAround(config.walk.around_steps_per_press, config.walk.around_extra_steps)


def _usable_offer(found: Any) -> bool:
    """An answer of the adapter's ``claim_test_offer`` the loop can use (``claim_test``, WP8.43)."""
    return isinstance(found, dict) and isinstance(found.get("what"), str) and isinstance(found.get("reached"), str) \
        and isinstance(found.get("target"), dict)


def _offer_identity(offer: dict[str, Any]) -> str:
    """The identity of the claim an open offer is about (``claims.claim_identity``, WP8.49), from the offer's
    own fields: also for an offer saved before the identity was kept."""
    return claim_identity(offer.get("where"), offer.get("key"), offer.get("text"), offer.get("written"))


def describe_presses(presses: Sequence[Action]) -> str:
    """``UP x3, A``; a walk (pathfinder switch) as ``walk to (36,20)``."""
    return actions_text(presses)


# ---------------------------------------------------------------------- goal ladder (WP8.18)


@dataclass
class LadderOutcome:
    """What one run of the goal ladder did (``run_ladder``): the log entry (``info``), the knowledge-base
    changes, the sentence for the model's next turn, and the calls' totals."""

    info: dict[str, Any]
    changes: list[Change] = field(default_factory=list)
    notice: str | None = None
    latency_s: float = 0.0
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    calls: int = 0


class _LadderStop(Exception):
    """The model server failed during a ladder: it ends there, changing nothing more."""


def pinned_copy(knowledge: _KB, goal: str) -> bool:
    """Whether ``goal`` has the words of a goal the operator pinned: the model's copy of it (WP8.30), which
    neither the ladder nor the goal menu asks about, as they never asked about a pinned goal."""
    return any(same_words(goal, p) for p in getattr(knowledge, "pinned", ()))


def ladder_candidates(config: Config, knowledge: _KB, turn: int, *, any_age: bool = False) -> list[str]:
    """The goals the ladder may ask about after ``turn``: stamped at least ``prompt.ladder_min_age`` turns
    before it and not asked about in the last ``prompt.ladder_gap`` turns, in the goals' order, never the
    model's copy of a pinned goal (``pinned_copy``). With ``any_age`` (the probe) every other goal."""
    out = []
    for goal in knowledge.goals:
        if pinned_copy(knowledge, goal):
            continue
        stamp = knowledge.goal_stamp(goal)
        if any_age:
            out.append(goal)
            continue
        if stamp is None or turn - stamp.turn < config.prompt.ladder_min_age:
            continue
        rec = knowledge.goal_ladder(goal)
        if rec is not None and rec.last is not None and turn - rec.last < config.prompt.ladder_gap:
            continue
        out.append(goal)
    return out


def oldest_goal(knowledge: _KB, goals: Sequence[str]) -> str:
    """The goal of ``goals`` written first (an unstamped one counts as oldest); ties: the first listed."""
    def key(g: str) -> tuple[int, int]:
        stamp = knowledge.goal_stamp(g)
        return (-1 if stamp is None else stamp.turn, goals.index(g))
    return min(goals, key=key)


def repeated_actions(turns: Sequence[TranscriptTurn], last: int) -> list[tuple[str, int]]:
    """The action lists sent twice or more over the last ``last`` turns that were played, most first (ties:
    the latest first), as ``describe_presses`` writes them."""
    counts: dict[str, list[int]] = {}
    recent = [t for t in turns if not t.skipped and t.requested][-last:] if last > 0 else []
    for t in recent:
        counts.setdefault(describe_presses(t.requested), []).append(t.turn)
    ranked = sorted(counts.items(), key=lambda kv: (-len(kv[1]), -kv[1][-1]))
    return [(a, len(ts)) for a, ts in ranked if len(ts) >= 2][:MAX_LADDER_REPEATS]


MAX_LADDER_REPEATS = 3
"""Action lists named in the last question at most."""

_NOTICE_TOKENS = 30
"""About how many tokens of an evidence line a notice quotes."""


def _ladder_default(question: LadderQuestion) -> int | str | None:
    """The answer a rung counts as when it was not answered: 0 (none) for a number, "no", nothing for text."""
    return {"number": 0, "yes_no": "no", "yes_text": "no", "pick": None, "text": None}[question.kind]


def run_ladder(
    config: Config,
    knowledge: _KB,
    model: Any,
    *,
    seed: int,
    turn: int,
    location: str | None,
    candidates: Sequence[str],
    goal: str | None = None,
    evidence: Callable[[str, str | None, int | None], dict[str, Any]] | None = None,
    spot: Callable[[str], str | None] | None = None,
    mark: str | None = None,
    repeats: Sequence[tuple[str, int]] = (),
    repeats_turns: int = 0,
    about: Callable[[str], str | None] | None = None,
    trigger: str | None = None,
) -> LadderOutcome:
    """Run the goal ladder once (see the module docstring, "Goal ladder") after ``turn``, on ``goal`` or, when
    None, on the one of ``candidates`` (rung 0 asks when there are two or more). ``evidence(goal, about,
    turns_ago)`` is the adapter's ``goal_evidence`` (a dict of lists), ``spot(goal)`` the sentence about the
    goal's coordinates, ``mark`` the progress mark now, ``repeats`` the action lists sent most over the last
    ``repeats_turns`` turns. Changes the knowledge base (and saves it); reads nothing from the game itself.
    Never raises for the model: a server failure ends the ladder (``outcome`` ``error``)."""
    p = config.prompt
    out = LadderOutcome(info={
        "trigger": trigger, "goal": None, "candidates": list(candidates), "age": None, "mark": mark,
        "rungs": [], "outcome": None, "changes": [], "notice": None,
    })
    info = out.info
    thinking = {"thinking": "off"} if config.model.thinking != "off" else {}

    def ask(rung: int, subject: str, items: Sequence[str] = (), extra: Sequence[str] = ()) -> tuple[Any, str | None, dict]:
        q = ladder_question(rung, subject, items, extra=extra)
        messages, text = ladder_prompt(q, location=location, knowledge=knowledge, goal=subject, turn=turn)
        r: dict[str, Any] = {"rung": rung, "name": q.name, "kind": q.kind, "evidence": list(q.lines), "prompt": text,
                             "raw": None, "answer": None, "text": None, "attempts": [], "seeds": [],
                             "check": None, "outcome": None}
        info["rungs"].append(r)
        for attempt in range(2):
            call = call_seed(seed, turn, LADDER_SEED_OFFSET + 2 * rung + attempt)
            r["seeds"].append(call)
            try:
                response = model.complete(messages, seed=call, schema=None, max_tokens=p.ladder_max_tokens, **thinking)
            except ModelError as exc:
                r["error"] = exc.as_record()
                raise _LadderStop from exc
            out.calls += 1
            out.latency_s += response.latency_s
            out.prompt_tokens = _add(out.prompt_tokens, response.prompt_tokens)
            out.completion_tokens = _add(out.completion_tokens, response.completion_tokens)
            r["raw"] = response.text
            try:
                answer, sentence = parse_ladder_answer(response.text, q.kind, q.choices, truncated=response.truncated,
                                                       rescue=p.reply_rescue)
            except InvalidReply as invalid:
                r["attempts"].append({"raw": response.text, "invalid_reason": invalid.reason, "message": invalid.message})
                messages = [*messages, {"role": "assistant", "content": response.text or "(empty reply)"},
                            {"role": "user", "content": ladder_retry_text(q, invalid.message)}]
                continue
            r["answer"], r["text"] = answer, sentence
            return answer, sentence, r
        r["unanswered"] = True
        r["answer"] = _ladder_default(q)
        return r["answer"], None, r

    def skipped(rung: int, name: str, why: str) -> None:
        info["rungs"].append({"rung": rung, "name": name, "skipped": why})

    def finish(outcome: str, changes: list[Change], notice: str | None) -> LadderOutcome:
        info["outcome"] = outcome
        out.changes += changes
        info["changes"] = [c.to_json() for c in out.changes]
        out.notice = notice
        info["notice"] = notice
        return out

    def short(text: str) -> str:
        return cut_text(" ".join(text.split()), _NOTICE_TOKENS)[0]

    def applied(changes: list[Change]) -> bool:
        return any(c.applied for c in changes)

    try:
        if goal is None:
            pool = list(candidates)
            if not pool:
                return finish("no_goal", [], None)
            if len(pool) >= 2:
                lines = [f"{g}{_ladder_tag(knowledge, g, turn)}" for g in pool]
                answer, _, r = ask(0, pool[0], lines)
                if answer is None:
                    goal = oldest_goal(knowledge, pool)
                    r["check"] = f"no usable answer: the oldest, {pool.index(goal) + 1}"
                else:
                    goal = pool[int(answer) - 1]
                    r["check"] = f"goal {answer} of {len(pool)}"
                r["outcome"] = "chosen"
            else:
                goal = pool[0]
        info["goal"] = goal
        stamp = knowledge.goal_stamp(goal)
        age = None if stamp is None else turn - stamp.turn
        info["age"] = age
        knowledge.ladder_ran(goal, turn)
        found: dict[str, Any] = {}
        if evidence is not None:
            try:
                found = evidence(goal, stamp.about if stamp is not None else None, age) or {}
            except Exception as exc:          # evidence is help; a failure leaves the rungs without it
                info["evidence_error"] = f"{type(exc).__name__}: {exc}"
        info["evidence"] = {k: list(v) for k, v in found.items() if isinstance(v, (list, tuple))}
        q = _q_goal(goal)

        # 1: done already?
        events = [str(e) for e in found.get("events") or ()]
        if events:
            answer, _, r = ask(1, goal, events)
            if answer:
                event = events[int(answer) - 1]
                r["check"] = f"event {answer} of {len(events)} is in the record"
                r["outcome"] = "done"
                info["event"] = event
                return finish("done", knowledge.ladder_done(goal, turn),
                              f"You said {q} was finished by this: {short(event)} It was taken off your goals.")
            r["check"], r["outcome"] = "0: none", "no"
        else:
            skipped(1, "done", "nothing happened in the game since it was written")

        # 2: blocked?
        blocks = [str(b) for b in found.get("blocks") or ()]
        if blocks:
            answer, _, r = ask(2, goal, blocks)
            if answer:
                block = blocks[int(answer) - 1]
                r["check"] = f"item {answer} of {len(blocks)} is in the record"
                r["outcome"] = "wait"
                info["block"] = block
                return finish("blocked", knowledge.ladder_wait(goal, turn, "blocked", f"blocked by: {short(block)}", mark,
                                                               block=block),
                              f"{q} now waits for that to change: you said this blocks it: "
                              f"{short(block)} It comes back by itself when that is no longer so.")
            r["check"], r["outcome"] = "0: none", "no"
        else:
            skipped(2, "blocked", "nothing stopped the player or came back the same here or in the goal's place")

        # 3: a step missing before it?
        answer, sentence, r = ask(3, goal)
        if answer == "yes" and sentence:
            changes = knowledge.ladder_first(goal, sentence, turn, place=location, about=about)
            r["check"] = "a step was named"
            if applied(changes):
                r["outcome"] = "step_first"
                return finish("step", changes, f'You said a step comes before {q}: "{short(sentence)}" is now your '
                                               "first goal.")
            r["outcome"] = "refused:" + ",".join(c.reason or "" for c in changes)
            info.setdefault("refused", []).extend(c.to_json() for c in changes)
        else:
            r["outcome"] = "no"

        # 4: too early?
        answer, _, r = ask(4, goal)
        if answer == "yes":
            r["outcome"] = "wait"
            return finish("too_early", knowledge.ladder_wait(goal, turn, "too_early", "you said it is too early for it", mark),
                          f"{q} now waits for something in the game to change: you said it is too early for it. "
                          "It comes back by itself when the game changes.")
        r["outcome"] = "no"

        # 5: worded wrong?
        names = [str(n) for n in found.get("names") or ()]
        here = None
        if spot is not None:
            try:
                here = spot(goal)
            except Exception:
                here = None
        answer, sentence, r = ask(5, goal, names, extra=[f"What is at the goal's coordinates: {here}"] if here else ())
        if answer == "yes" and sentence:
            changes = knowledge.ladder_reword(goal, sentence, turn, about=about)
            r["check"] = "a new wording was given"
            if applied(changes):
                r["outcome"] = "reworded"
                return finish("reworded", changes, f'{q} is now worded "{short(sentence)}".')
            r["outcome"] = "refused:" + ",".join(c.reason or "" for c in changes)
            info.setdefault("refused", []).extend(c.to_json() for c in changes)
        else:
            r["outcome"] = "no"

        # 6: not real? Only with ``prompt.ladder_unreal`` (off by default: the 12B said yes every time), and
        # only when the game's text of the goal's turn was recorded: a goal written before the switch, or
        # by the operator, has no record, and "no text was on screen" would be false.
        if not p.ladder_unreal:
            skipped(6, "unreal", "not asked (prompt.ladder_unreal is off)")
            answer, r = None, {}
        elif stamp is None or stamp.seen is None:
            skipped(6, "unreal", "no record of the game's text on the turn it was written")
            answer, r = None, {}
        else:
            answer, _, r = ask(6, goal, ladder_origin_lines(stamp, turn))
        if answer == "yes":
            r["outcome"] = "set_aside"
            return finish("unreal", knowledge.ladder_unreal(goal, turn),
                          f"{q} was set aside: you said nothing in the game asked for it. It stays aside until "
                          "something in the game changes.")
        r["outcome"] = "no"

        # 7: then what will you do differently? (or wait, at the limit)
        streak = knowledge.ladder_end_streak(goal, mark)
        record = knowledge.ladder_reached_end(goal, mark)
        if streak >= p.ladder_limit:
            # Counted on the story mark (flags, milestones, key items), not on everything that happens:
            # the ladder's own evidence lists first arrivals and the like, so "nothing new in the game"
            # contradicted it (WP7.34).
            skipped(7, "plan", f"reached the last question {streak} times with the same story mark: it waits")
            return finish("ladder_limit",
                          knowledge.ladder_wait(goal, turn, "ladder_limit",
                                                "the game's story did not move on while you followed it", mark, record),
                          f"{q} now waits for the game's story to move on: you came to the last question about "
                          f"it {streak} times and the game's story did not move on between. It comes back by itself "
                          "when it does.")
        answer, _, r = ask(7, goal, ladder_repeats_lines(repeats, repeats_turns))
        if isinstance(answer, str) and answer:
            change = knowledge.set_next(answer, turn, turn + 1, location)
            knowledge.save()
            r["outcome"] = "next"
            return finish("plan", [change] if change is not None else [],
                          f'You kept {q} and said what you will do differently: "{short(answer)}".')
        knowledge.save()
        r["outcome"] = "no_plan"
        return finish("kept", [], None)
    except _LadderStop:
        knowledge.save()
        return finish("error", [], None)


def _q_goal(goal: str) -> str:
    return f'"{goal}"'


def _ladder_tag(knowledge: _KB, goal: str, turn: int) -> str:
    stamp = knowledge.goal_stamp(goal)
    if stamp is None:
        return ""
    where = f", while in {stamp.place}" if stamp.place else ""
    return f"  [written turn {stamp.turn}{where}, {turn - stamp.turn} turns ago]"



Observer = Callable[[str, dict[str, Any]], None]
"""A live watcher of a trial, called as ``observer(name, data)``. Events, in order:

- ``trial_start``: scenario, budget_turns, seed, idle_frames, milestones, first_turn
  (1, or the turn after the checkpoint a resumed trial starts from; the last turn is
  ``first_turn + budget_turns - 1``), resumed_from (None, or ``{"turn", "checkpoint"}``),
  operator_dir (the trial's ``operator/`` folder, where a watcher may write ``save.txt``)
- ``tips``: turn, tips (``TipEntry.view`` each: id, text, source, on, places, turns, turns_left, shown,
  shown_now), note. Right after ``trial_start`` when the trial has tips, and when a tip's turns ran out;
  ``turn_start`` and an ``operator`` event that changed the tips carry ``tips`` too (WP8.29).
- ``reflection_call``: turn, trigger. Only with the ``reflection`` switch: just
  before the reflection call that follows ``turn``. It comes after that turn's
  ``turn_end`` and before the next ``turn_start``. ``trigger`` is ``event``,
  ``milestone``, ``interval``, ``area`` or ``escalation``, or several joined by ``+``.
- ``reflection``: turn, trigger, reasoning (None if no valid reply), changes
  (one plain line per change), invalid_reason (None, a reply reason code, or
  ``model_error:<kind>``), latency_s
- ``ladder_call``, ``ladder``: only with ``goal_ladder``, in place of ``reflection_call`` and ``reflection`` for a
  pause an area notice or an escalation started (module docstring, "Goal ladder"): ``ladder_call`` (turn,
  trigger) before the first question, ``ladder`` (turn, trigger, goal, outcome, rungs: ``{rung, name, answer,
  outcome}`` or ``{rung, name, skipped}`` each, changes: one plain line each, notice) after the last.
- ``menu_call``, ``menu``: only with ``goal_menu``, before the reflection an area notice or an escalation started
  (module docstring, "Goal menu"), when a menu is asked: ``menu_call`` (turn, trigger, goal) before the call,
  ``menu`` (turn, trigger, goal, pick, picked: ``keep``, a candidate's kind, ``own`` or None for an unusable
  reply, text, changes: one plain line each, notice, reflection_skipped) after it.
- ``step``: only with ``intent`` (WP8.37), when the model's current step changed (turn, changes: the dicts of
  ``extra["step"]["changes"]``, step: the active step after them or None).
- ``story_call``, ``story``, ``story_failed``: only with ``[story] enabled``. Between turns, when a stretch of
  play is closed: ``story_call`` (turn, first_turn, last_turn) just before the model is asked, then ``story``
  (turn, first_turn, last_turn, places, text, written_at, latency_s, entries: how many so far) or
  ``story_failed`` (turn, first_turn, last_turn, reason). The story is for people reading the run: the model
  that plays never sees it, and a story call never changes a turn.
- ``character_call``, ``character``, ``character_failed``: only with ``character``. ``character_call`` (turn) just
  before the call that writes the character sheet, before the first ``turn_start`` of a trial that has none;
  then ``character`` (turn, text, old: None, by: ``start``, cut, latency_s) or ``character_failed`` (turn,
  reason). ``character`` is also sent, with ``by`` ``reflection`` and the old text, after a ``reflection`` that
  rewrote the sheet.
- ``turn_start``: turn, mode, location, facts_text, dialog_text, map_text, explored_text
  (``Observation.explored_text``: what has been seen of the current place, whatever the
  ``exploration_map`` switch says), stuck_level, nudge (the level 1 nudge and the area
  notice, joined when both fire), hint, hints (each hint in this prompt: turn, text, nth, of: shown in
  its nth of ``of`` prompts), goals (the knowledge base's goals; empty without it),
  side_goals (the knowledge base's side goals; present only with the ``side_goals`` switch),
  knowledge (None without the knowledge base, else ``{"goals": [...], "entries": [{"name", "text"}, ...]}``, plus
  ``"side_goals": [...]`` with the switch: the whole memory as the turn starts), team and opposing (lists of ``TeamMember`` as dicts:
  ``name, level, hp, hp_max, status (list), fainted, icon_key``; the player's team, and the side
  being fought while a fight is on; empty for an adapter that does not say), hud (None, or the web
  viewer's place panel, WP8.32: ``{"place", "badges": [{"name", "have", "icon_key"}], "counters":
  [{"label", "text"}]}``; also in the record as ``extra["hud"]``; never in the prompt)
- ``icon``: key, png (bytes). A picture for a ``icon_key`` (a team member's or a hud badge's), sent
  once per trial, before the first ``turn_start`` or ``turn_end`` that mentions the key. Only when the
  adapter has ``icon()`` and knows the key. The same file is kept in the trial folder's ``icons/``.
- ``model_call``: turn, attempt (0 or 1), just before the model is asked
- ``reply``: turn, attempt, raw, thinking, latency_s, invalid_reason, prompt_tokens,
  completion_tokens, cached_tokens, server_timings, first_token_s, cost_usd (this call's numbers; None
  where the server did not say), truncated, and for a valid
  reply reasoning, actions (as text), note and comment (the comment as kept, after any
  cut; None when none was made or the ``commentary`` switch is off). Sent before any
  button is pressed.
- ``model_error``: turn, attempt, kind, message
- ``knowledge``: turn, changes (with the ``side_goals`` switch also goals and side_goals as they are after the writes; one plain line per change, such as
  ``wrote 'x': ...``, ``deleted 'x'``, ``refused 'x': full``). Only with the
  knowledge base, and only when the reply wrote something; after ``reply``
  and before the buttons are pressed.
- ``text_box``: turn, text, mode, new, advance, by. A text box of the game as it goes by, while
  the turn's buttons are pressed (between ``reply`` and ``turn_end``, or ``manual_press``): each box
  once per act, in the order the game shows them. ``text`` is the whole box (a box that scrolls on
  repeats the line it scrolled up); ``mode`` the coarse mode it was shown in; ``new`` True when it
  starts a new conversation (the first box since the player could move, or since the mode
  changed); ``advance`` True when the box has finished printing and A or B is about to be pressed
  on it, sent before that press goes out, so a watcher may hold the picture there (the watch
  window's reading pause does); ``by`` who presses then: ``model``, ``auto`` (the
  ``auto_advance_text`` help) or ``operator`` (a person's own press), else None. Also sent, with
  ``advance`` False, for a box that went by on its own (a battle message that advances by itself)
  and for the message the act ended on (a box or a question), which is not sent again when the
  next act advances it. Only with an observer and an adapter that has the optional attribute
  ``on_text_box``; the loop sets it for the trial and clears it at the end. Nothing changes in
  the game: the adapter calls it between frames.
- ``turn_end``: turn, skipped, feedback, stop_event, executed, seen_text,
  milestones_new, milestones, frames, team, opposing, hud (as of the end of the turn)
- ``checkpoint``: turn, file (the checkpoint's file name), reason (``interval``,
  ``milestone``, ``manual`` or ``event``), and for ``manual`` also save_name (None when none was
  asked for) and error (None, or why the named save could not be made); for ``event`` (WP5.9), and
  for an interval checkpoint that took a moment's labels, also labels. A manual
  checkpoint is written before the turn's ``turn_end``; the others after it. The rolling
  ``latest.state`` sends no event.
- ``paused``: paused (True: the loop is holding before ``turn``; False: it goes on to play it),
  turn, why (``start``, ``request``, ``press``, ``inspect``, ``step``, ``step_done``, ``resume``). Pausing
  is the operator console's (``Operator``); a level 3 wait for help sends nothing.
- ``operator``: turn (the turn the command comes before), kind (``hint``, ``goals``, ``command``,
  ``checkpoint_load``, ``unknown``), text, result (plain lines saying what was done), refused
  (None, or why nothing was done), and for ``goals`` also before / after (the knowledge base as
  ``{"goals", "entries"}`` just before and after the change; None without one)
- ``manual_press``: turn, button, executed, stop_event, feedback, frames, seen_text: one press of
  the operator's, just after it ran
- ``cards`` (WP8.36): turn, cards (the adapter's ``inspect_cards``: ``[{"key", "title", "groups": [{"title",
  "lines"}]}]``; empty when it has none), sandbox (True: read from a look-around's game), time, error (None, or
  why there are none). On the operator's ``cards``, when the loop starts holding, and after a look-around.
- ``inspect_start``: turn, time. A look-around began before ``turn`` (the game was snapshot).
- ``inspect_press``: turn, n (presses so far), button, executed, stop_event, feedback, frames (this press's),
  seen_text, screen (the adapter's ``dialog_text`` after it: the menu or text on screen), mode, location.
  ``text_box`` events sent while it runs carry ``inspect: True``.
- ``inspect_end``: turn, restored (every check matched), presses (the buttons), why, check (``adapter.restore``'s
  dict). Followed by ``cards`` of the model's game.
- ``manual_turn``: turn, buttons, executed, stop_event, feedback, seen_text, milestones_new,
  milestones, frames, team, opposing, hud: the burst of presses written as turn ``turn`` (sent
  instead of ``turn_start`` and ``turn_end`` for a turn the operator played)
- ``trial_end``: end_reason, turns, error; also ``last_turn`` (the last turn played), ``saved_turn`` and
  ``saved_file`` (the newest checkpoint on disk, read back from the trial folder: None when there is
  none) and ``quit`` (true when the operator's ``quit`` ended the trial); ``stopped_because`` (plain
  words) and ``stopped_by`` (``spending`` or ``room``) only when the harness itself stopped it: the run's
  spending limit (``harness.core.spending``), or a server that cut the prompts (``harness.core.cut_prompts``)

An observer must not touch the adapter or the emulator. The data is what the
harness knows, not what the model is shown, so it ignores the help switches.

The pieces of a streamed reply do not come through here: the model client hands
them to its own ``on_delta`` callback while a call is running. A reflection's
second try sends no event of its own."""


def run_trial(
    config: Config,
    adapter: Adapter,
    model: Model,
    trial: TrialLog,
    scenario: Scenario,
    *,
    seed: int,
    idle_frames: int,
    operator: Operator | None = None,
    should_stop: Callable[[], bool] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    observer: Observer | None = None,
    resume: ResumeFrom | None = None,
    rolling_checkpoint: bool = True,
    start_paused: bool = False,
) -> TrialResult:
    """Play one trial and finalise its log. Never raises for model or game trouble;
    an unexpected exception is recorded as end reason ``error`` and re-raised.

    ``observer(name, data)`` is told what the loop is doing as it happens (see
    ``Observer``). It only watches: nothing it does or raises changes the trial.
    ``resume`` starts the trial from a checkpoint (``idle_frames`` is then ignored and
    should be 0). ``rolling_checkpoint`` False leaves out ``latest.state`` (for tests that
    show it changes nothing). ``start_paused`` holds the loop before the first turn, as an
    operator's ``pause`` would (see ``Operator``); ``sleep`` is the wait between looks at the
    operator folder while paused."""
    loop = _Trial(config, adapter, model, trial, scenario, seed, idle_frames, operator or Operator(trial), should_stop, sleep, observer)
    loop.resume = resume
    loop.rolling_checkpoint = rolling_checkpoint
    loop.paused = start_paused
    try:
        loop.run()
    except KeyboardInterrupt:
        loop.result.end_reason = "stopped"
    except Exception as exc:
        loop.result.end_reason = "error"
        loop.result.error = f"{type(exc).__name__}: {exc}"
        loop.finish()
        raise
    loop.finish()
    return loop.result


@dataclass
class _Pending:
    """A turn record held back until the reflection that follows it has run."""

    record: TurnRecord
    screenshot: Any
    reason: ReflectionReason
    trigger: str


@dataclass
class _Inspect:
    """A look-around in progress (WP8.36): the adapter's snapshot, and the presses made since."""

    turn: int
    snapshot: Any
    started: str
    presses: list[dict[str, Any]] = field(default_factory=list)


INSPECT_KEEPS: tuple[str, ...] = ("inspect_start", "inspect_press", "inspect_end", "cards", "pause")
"""Operator kinds a look-around goes on through; any other command puts the game back first (WP8.36)."""
INSPECT_MAX_PRESSES = 500
"""Presses one look-around takes; more are refused (Done, then look around again)."""


@dataclass
class _Burst:
    """The operator's presses since the controls were taken, until they make a turn record."""

    turn: int
    observation: Observation
    frame: int
    time: str
    buttons: list[Button] = field(default_factory=list)
    results: list[ActResult] = field(default_factory=list)


GOAL_LISTS: dict[str, Callable[[KnowledgeBase, list[str], int], list[Any]]] = {
    "goals": lambda kb, items, turn: kb.apply(items, [], turn, park_old=False),  # a human's removal is meant
    "side_goals": lambda kb, items, turn: kb.apply(None, [], turn, side_goals=items),
    "set_aside": lambda kb, items, turn: kb.apply(None, [], turn, set_aside=items),
    "pinned": lambda kb, items, turn: kb.apply(None, [], turn, pinned=items),  # the only way to change them
}
"""Operator command kind -> how it replaces that list of the knowledge base (returns the
``Change``s). A further list is one more entry here, plus its kind in
``harness.core.operator.KINDS``, in ``harness.core.runlog`` (``INTERVENTION_KINDS`` and
``ASSISTING_KINDS``), in the CLI's choices and a line in ``_operator_note``. An operator's goals
replacement does not set the old goals aside (``park_old=False``)."""

TIP_KINDS: tuple[str, ...] = ("tip", "tip_edit", "tip_on", "tip_off", "tip_remove")
"""Operator command kinds that change the trial's tips (``harness.core.tips.TipBook``, WP8.29):
``tip`` (a tip: JSON ``{"text", "places", "turns"}`` or plain text with ``places:`` / ``turns:`` lines),
``tip_edit`` (``N`` then such a tip: replaces tip N's text, places and turns), ``tip_on`` / ``tip_off``
(``N``) and ``tip_remove`` (``N`` or ``all``). Each makes the trial assisted."""


class _Trial:
    def __init__(self, config, adapter, model, trial, scenario, seed, idle_frames, operator, should_stop, sleep, observer=None):
        self.config: Config = config
        self.adapter: Adapter = adapter
        self.model: Model = model
        self.trial: TrialLog = trial
        self.scenario: Scenario = scenario
        self.seed: int = seed
        self.idle_frames: int = idle_frames
        self.operator: Operator = operator
        self.should_stop = should_stop or (lambda: False)
        self.sleep = sleep
        self.observer = observer

        self.history = History.from_config(config)
        self._act_clocks: dict[int, int] = {}     # WP7.74: the adapter's act clock at each turn's prompt
        self.notes = Notes.from_config(config, trial.notes_path)
        self.knowledge: KnowledgeBase | None = (
            KnowledgeBase.from_config(config, trial.knowledge_path) if config.help.knowledge_base else None
        )
        self.detector = StuckDetector(config.stuck)
        self.walk_reminder = WalkReminder()  # the reminder that walks exist, after blocks (harness.core.stuck)
        self.walk_reminders_shown = 0
        # the turns the explore action is offered (help.explore_action, WP7.33; harness.core.stuck)
        self.explore_window = ExploreWindow(config.prompt.explore_turns)
        self._explore_offered = False  # offered on the turn being played
        # a claim's test (help.claim_test, WP8.43; harness.core.stuck.ClaimTestWindow)
        self.claim_tests = ClaimTestWindow(config.prompt.claim_test_turns, config.prompt.claim_test_cooldown)
        self._claim_test_target: dict[str, Any] | None = None  # the open offer's target on the turn being played
        # the go_to trip under way (WP8.47; harness.core.journey): kept in every run, shown under help.journey
        self.journeys = JourneyKeeper(config.prompt.journey_turns, config.stuck.journey_quiet_turns)
        self.said_pressed = SaidVsPressed()   # WP8.54: a menu entry said and another pressed, kept for a few turns
        self._journey_held = 0  # turns whose notice the journey held (help.journey)
        self.result = TrialResult(passed=False, end_reason="budget", turns=0)
        self.frames = 0
        self.feedback: str | None = None
        self.seen_text: tuple[str, ...] = ()
        self._matchup_line: str | None = None   # WP8.52: the matchup line the last prompt showed, if any
        self.last_actions: str | None = None
        self.last_result: str | None = None  # the adapter's result line of the last act (None after a skip)
        self.last_skipped = False
        self.model_errors_in_a_row = 0
        self.prompt_watch = PromptWatch() if config.run.stop_on_cut_prompts else None
        self._stopped_by: str | None = None
        self._skipped_invalid = False  # the last model turn was skipped for an invalid reply (thinking on demand)
        self.finished = False

        # knowledge base and reflection
        self.recall: tuple[str, ...] = ()
        self.knowledge_notice: str | None = None
        self.adapter_text = ""
        self.transcript: list[TranscriptTurn] = []  # the latest turns (at most _TRANSCRIPT_KEEP), for reflections
        self._looked_back_turn = 0  # the turn the last reflection with a valid reply followed
        # goal review: the stretch since the last reflection with a valid reply (turns whose novelty was
        # new, turns with a novelty set, milestones), which says whether a goal can be at the limit
        self._stretch = {"turns_new": 0, "turns_counted": 0, "milestones": 0}
        self.last_reflection_turn = 0
        self._escalation_goals: tuple[str, ...] | None = None  # the goals at the previous escalation of a series
        self._escalation_turn: int | None = None  # the turn of the previous escalation
        self.pending: _Pending | None = None
        self._last_location: str | None = None  # Observation.location when the last model turn began
        self._loaded_this_turn = False
        self._icon_keys: set[str] = set()  # keys whose icon has been asked for in this trial
        self._ladder_mark: str | None = None  # goal_ladder: the progress mark at the last turn's start
        self._menu_turn: int | None = None  # goal_menu: the turn the last menu followed (asked)
        self.clue_index = ClueIndex()        # WP8.39: the adapter's texts as last matched, and the clues shown
        # WP8.42: (the feedback carrying a clue line, the matcher's dict) until a prompt shows that feedback
        self._clue_pending: tuple[str, str, list[dict[str, Any]], int] | None = None   # (feedback, blocker, shown, act)
        self._menu_log: deque[dict[str, Any]] = deque(maxlen=MENU_LOG_TURNS)  # goal_menu: per turn, notes and novelty

        # the story of the trial ([story]; see harness.core.story)
        self.story: StoryKeeper | None = StoryKeeper(config.story, trial.path) if config.story.enabled else None
        # recaps of earlier play (WP8.34; harness.core.recap): the harness's are built in every run, shown
        # only under help.recap; the model's (prompt.recap_source "model") only with the switch on
        self._recap_model = bool(getattr(config.help, "recap", False)) and config.prompt.recap_source == "model"
        points = getattr(adapter, "recap_points", None)
        self.recap = RecapKeeper(config.prompt.recap_turns, config.prompt.recap_tokens,
                                 points if callable(points) else None, model_source=self._recap_model,
                                 allow=allowed_views(config.help))   # what a shown recap may repeat (WP8.41)
        self._fed: TurnRecord | None = None   # the last record _log gave the recaps
        # the model's current step (help.intent, WP8.37; harness.core.intent), kept in the knowledge base
        self.steps: StepKeeper | None = (
            StepKeeper.from_kb(self.knowledge, config.prompt.step_turns)
            if getattr(config.help, "intent", False) and self.knowledge is not None else None
        )
        self._step_saved: tuple[Any, ...] | None = None   # the step before this turn's prompt (WP8.58)

        # resuming and checkpoints
        self.resume: ResumeFrom | None = None
        self.rolling_checkpoint = True
        self.prior_milestones: set[str] = set()
        # checkpoints at moments worth a test, and the index of every checkpoint (WP5.9; eventsaves.py)
        run_cfg = config.run
        self.event_saves = EventSaver(trial.checkpoints_dir, enabled=run_cfg.event_checkpoints,
                                      gap=run_cfg.event_checkpoint_gap, cap=run_cfg.event_checkpoint_max,
                                      wait=run_cfg.event_checkpoint_wait,
                                      game_of=lambda turn: self._save_info())  # a moment not saved: the game now
        self._core_moments: list[SaveMoment] = []   # the stalls the prompt of this turn showed

        # the operator console (see Operator)
        self.paused = False  # the operator wants the loop held at turn boundaries
        self._holding = False  # the loop is holding now (the observer was told)
        self._inbox: deque[Command] = deque()  # commands read but not yet applied
        self._burst: _Burst | None = None
        self._inspect: _Inspect | None = None  # a look-around in progress (WP8.36)
        self._save_waiting: str | None = None  # a save asked for while a burst was open
        self._quit = False  # the operator's ``quit`` ended the trial
        self._acting: tuple[int, str] | None = None  # (turn, "model" or "operator") while act runs, for text_box
        # what the operator did since the last turn record, for the next one
        self._carry_ops: list[dict[str, Any]] = []
        self._carry_intervention: Intervention | None = None
        self._carry_changes: list[dict[str, Any]] = []
        # and for the next model prompt
        self._hints: list[str] = []
        self._hint_places: tuple[str, ...] = ()           # where the hints above are shown (WP8.62)
        self._carried_hint_places: tuple[str, ...] = ()
        self._hints_elsewhere: list[_ActiveHint] = []     # not shown this turn: the player is in another place
        self._carried_hint_turns: int | None = None  # ``_hint_turns`` of the hints the last carry took
        self._hint_turns: int | None = None  # the largest ``turns: N`` of the queued hints (``hint_text_and_turns``)
        self._operator_notes: list[str] = []
        self._active_hints: list[_ActiveHint] = []  # hints being shown for ``prompt.hint_turns`` turns
        # the tips: the config's (help.tips) and the operator's (WP8.29)
        self.tips = TipBook(config.prompt.tips, bool(config.help.tips))
        self._last_comment: tuple[int, str] | None = None  # (turn, text) of the previous turn's comment
        # help.character (WP8.22): the last few comments (turn, text), and answered turns since the last one
        self._recent_comments: deque[tuple[int, str]] = deque(maxlen=REWORDED_WINDOW)
        self._quiet_turns = 0
        self._last_shown_comment: int | None = None   # the turn of the last comment not held by min_gap (WP8.23)
        self._pending_moment: str | None = None   # the last act's moment, asked about in the next prompt
        # Under a monologue level (``low``, ``high``, ``always``): the last act's moments, whether text went by in it
        # and whether an episode was on before it; the ask is decided when the next prompt is built (``_monologue_ask``).
        self._pending_act: tuple[tuple[Any, ...], bool, bool] | None = None
        self._moment_asked: str | None = None     # the moment this turn's prompt asked a comment on
        self._character_tried = False  # help.character: the sheet call was made (or not needed) in this trial

    def notify(self, name: str, **data: Any) -> None:
        """Tell the observer, if there is one. A watcher can never break a trial."""
        if self.observer is None:
            return
        try:
            self.observer(name, data)
        except Exception:
            pass

    def _text_box(self, info: dict[str, Any]) -> None:
        """The adapter's ``on_text_box``: pass the box on to the observer (see ``Observer``)."""
        turn, who = self._acting or (None, None)
        by = None
        if info.get("advance"):
            by = "operator" if who in ("operator", "inspect") else ("auto" if info.get("auto") else "model")
        extra = {"inspect": True} if who == "inspect" else {}  # a look-around's box (WP8.36): no turn's text
        self.notify("text_box", turn=turn, text=str(info.get("text") or ""), mode=info.get("mode"),
                    new=bool(info.get("new")), advance=bool(info.get("advance")), by=by, **extra)

    def _act(self, turn: int, who: str, presses: Sequence[Action], auto_advance_text: bool,
             walk_around: WalkAround | None = None, explore: bool | None = None,
             claim_test: Any = None) -> ActResult:
        """``adapter.act``, with the turn and who pressed known to ``_text_box`` meanwhile.
        ``walk_around``, ``explore`` and ``claim_test`` are passed only when set (their switches are on), so
        an adapter without the keywords is called exactly as before."""
        self._acting = (turn, who)
        kwargs: dict[str, Any] = {}
        if walk_around is not None:
            kwargs["walk_around"] = walk_around
        if explore is not None:
            kwargs["explore"] = explore
        if claim_test is not None:
            kwargs["claim_test"] = claim_test
        try:
            return self._with_clue(self.adapter.act(presses, auto_advance_text=auto_advance_text, **kwargs))
        finally:
            self._acting = None

    def _with_clue(self, result: ActResult) -> ActResult:
        """``result`` with ``clue_note`` and ``clues`` filled from the adapter's ``clue_trigger`` (WP8.39): the
        earlier texts that share a rare name with the blocker (``harness.core.clues.match``, over the adapter's
        ``seen_texts``). Run whatever the switches say (the log keeps it); never fails the act."""
        trigger = getattr(result, "clue_trigger", None)
        seen = getattr(self.adapter, "seen_texts", None)
        if not isinstance(trigger, dict):
            return result
        if seen is None or trigger.get("kind") == "error":
            return replace(result, clues=dict(trigger))
        try:
            line, found = clue_match(self.clue_index, seen(), trigger)
        except Exception as exc:  # noqa: BLE001 - a clue is help, never a reason to lose the act
            return replace(result, clues={**trigger, "error": f"{type(exc).__name__}: {exc}"})
        return replace(result, clue_note=line, clues=found)

    def _commit_clue(self) -> None:
        """A prompt was just built with ``self.feedback``: when that feedback carries the clue line of the
        model's last act, write the clue's repeat record (``ClueIndex.commit``; WP8.42). Matching never writes
        it, so a look-around's presses, an operator's, or a run with the switch off hold nothing back."""
        pending, self._clue_pending = self._clue_pending, None
        if pending is not None and pending[0] == self.feedback:
            _, blocker, shown, now = pending
            self.clue_index.commit(blocker, shown, now)

    def _icons_for(self, *sides: Sequence[Any]) -> None:
        """Send each new icon key's picture once and keep it in the trial folder. Reads the game's
        data through the adapter, never steps it; any failure is ignored (a picture is a nicety)."""
        icon = getattr(self.adapter, "icon", None)
        if icon is None:
            return
        for side in sides:
            for member in side:
                key = getattr(member, "icon_key", None)
                if not key or key in self._icon_keys:
                    continue
                self._icon_keys.add(key)
                try:
                    png = icon(key)
                    if png:
                        self.trial.save_icon(key, png)
                        self.notify("icon", key=key, png=png)
                except Exception:
                    pass

    def _hud_now(self, fallback: Any) -> Any:
        """The adapter's place panel after the presses (``hud_now``, RAM reads only), else ``fallback``."""
        hud_now = getattr(self.adapter, "hud_now", None)
        if hud_now is None:
            return fallback
        try:
            return hud_now()
        except Exception:
            return fallback

    # ------------------------------------------------------------------ run

    def run(self) -> None:
        if self.observer is not None and hasattr(self.adapter, "on_text_box"):
            self.adapter.on_text_box = self._text_box  # text boxes to the observer as they go by
        if self.resume is None:
            self.adapter.start(self.scenario, self.idle_frames)
            self.frames = self.idle_frames
            first = 1
        else:
            before = start_from_checkpoint(self.adapter, self.resume.checkpoint, keep_memory=self.resume.keep_memory)
            self.prior_milestones = set(before)
            self.result.milestones_before = list(before)
            self.frames = self.resume.frames
            first = self.resume.turn + 1
            self.last_reflection_turn = self.resume.turn
            if self.resume.keep_memory:
                self._inherit_stuck(self.resume.checkpoint)
                self._inherit_hints(self.resume.checkpoint)
                self._inherit_tips(self.resume.checkpoint, self.resume.turn + 1)
                self._inherit_explore(self.resume.checkpoint)
                self._inherit_menu(self.resume.checkpoint)
                if self.story is not None:
                    cp = self.resume.checkpoint
                    self.story.load_carried(cp.with_name(cp.name + STORY_SUFFIX), up_to_turn=self.resume.turn)
                cp = self.resume.checkpoint
                self.recap.load_carried(cp.with_name(cp.name + RECAP_SUFFIX), up_to_turn=self.resume.turn)
            if self.resume.restore is not None:
                self.resume.restore(self)
        self.result.first_turn = first
        watch_scenario(self.adapter, self.scenario)
        self._note_milestones(first - 1)
        self.notify(
            "trial_start",
            scenario=self.scenario.name,
            budget_turns=self.scenario.budget_turns,
            seed=self.seed,
            idle_frames=self.idle_frames,
            milestones=list(self.result.milestones),
            first_turn=first,
            resumed_from=None if self.resume is None else {"turn": self.resume.turn, "checkpoint": str(self.resume.checkpoint)},
            operator_dir=str(self.operator.dir),
        )
        if self.tips.entries:  # the watch window lists the tips before the first turn
            self.notify("tips", turn=first - 1, tips=self.tips.listing(None))
        for turn in range(first, first + self.scenario.budget_turns):
            if self.should_stop():
                self.result.end_reason = "stopped"
                return
            if self._own_stop(turn):
                return
            gate = self._gate(turn)
            if gate == "stop":
                self.result.end_reason = "stopped"
                return
            if gate == "model":
                self._turn(turn)
            # else the operator's presses were written as this turn (see Operator)
            self.result.turns = turn - first + 1
            if self.result.end_reason in ("passed", "failed", "error"):
                return
            self._story_step()
            self._recap_step()
            if turn % self.config.run.checkpoint_interval == 0:
                self._checkpoint(self.trial.checkpoint_path(turn=turn), turn, "interval")
        self.result.end_reason = "budget"

    def _own_stop(self, turn: int) -> bool:
        """Before ``turn``: when the run's spending limit (``harness.core.spending``) lets no further call be
        made, or the server has cut the last prompts (``harness.core.cut_prompts``), save the game as the
        operator's ``quit`` does and end the trial as ``stopped``, saying why."""
        meter = getattr(self.model, "spending", None)
        for kind, watch in (("spending", meter), ("room", self.prompt_watch)):
            why = watch.blocked() if watch is not None else None
            if why is not None:
                break
        else:
            return False
        self._stopped_by = kind
        self._manual_save(turn - 1, "", None)
        self.result.end_reason = "stopped"
        self.result.stopped_because = why
        print(f"[harness] {why} Saved after turn {turn - 1}, stopping.", file=sys.stderr)
        return True

    def finish(self) -> None:
        if self.finished:
            return
        self.finished = True
        if self._inspect is not None:  # a look-around is never left in the game (WP8.36)
            try:
                self._end_inspect(self._inspect.turn, "the trial ended")
            except Exception:
                pass
        if self.observer is not None and getattr(self.adapter, "on_text_box", None) == self._text_box:
            try:
                self.adapter.on_text_box = None
            except Exception:
                pass
        if self._burst is not None:  # presses already made must be in the log, even after Ctrl-C
            try:
                turn = self._burst.turn
                self._end_burst(turn)
                self.result.turns = turn - self.result.first_turn + 1
            except Exception:
                pass
        if self.pending is not None:
            pending, self.pending = self.pending, None
            pending.record.extra.setdefault(
                "reflection", {"trigger": pending.trigger, "skipped": "the trial ended before it could run"}
            )
            self._log(pending.record, pending.screenshot)
        if self.story is not None and self.result.end_reason in ("passed", "failed", "budget"):
            self._story_step(final=True)
        self.result.passed = self.result.end_reason == "passed"
        self.result.stuck = self.detector.summary()
        self.result.stuck["walk_reminders"] = self.walk_reminders_shown
        if self.config.help.explore_action:
            self.result.stuck["explore_windows"] = self.explore_window.windows
        if getattr(self.config.help, "claim_test", False):
            self.result.stuck["claim_test_offers"] = self.claim_tests.offers
        self.result.stuck["journey_held"] = self._journey_held      # in every run since WP7.89
        because = self.result.stopped_because
        self.trial.finalize(self.result.end_reason, error=self.result.error, turns_played=self.result.turns,
                            **({"stopped_because": because} if because else {}))
        saved_turn, saved_file = None, None
        try:  # what is on disk, read back, never assumed
            cp = newest_checkpoint(self.trial.path)
            saved_turn, saved_file = cp.turn, cp.state.name
        except Exception:
            pass
        self.notify("trial_end", end_reason=self.result.end_reason, turns=self.result.turns, error=self.result.error,
                    last_turn=self.result.first_turn + self.result.turns - 1, saved_turn=saved_turn,
                    saved_file=saved_file, quit=self._quit,
                    **({"stopped_because": because, "stopped_by": self._stopped_by} if because else {}))

    # ----------------------------------------------------------------- turn

    def _with_ledger(self, observation: Observation) -> Observation:
        """Under ``local_ledger`` (WP7.81) the target line and the untried lists are those of the visit's ledger, where
        it has any: everything after this, the goal menu's candidates too, reads them from the observation."""
        if observation.ledger is None or not self.config.help.local_ledger:
            return observation
        return replace(observation, **{k: observation.ledger[k] for k in ("target_text", "untried_text", "untried_reach_text")})

    def _turn(self, turn: int) -> None:
        intervention, hint, operator_note, ops, op_changes = self._take_carry(turn)

        observation = self.adapter.observe()
        plain, observation = observation, self._with_ledger(observation)
        woken = self._wake_waiting(turn, observation) if self.config.help.goal_ladder else None
        if self.pending is not None:
            self._finish_pending(observation)

        # The go_to trip under way (WP8.47): computed always. Since WP7.89 the detector is told in every run (a trip
        # crossing toward its place is purposeful travel, not a stall); help.journey decides only the line.
        journey_on = bool(getattr(self.config.help, "journey", False))
        self.journeys.begin(observation.location, self._journey_here())
        journey_quiet = self.journeys.quiet()
        status = self.detector.observe(
            turn,
            self.adapter.fingerprint(),
            observation.progress,
            skipped=self.last_skipped,
            actions=None if self.last_actions is None else [self.last_actions],
            novelty=observation.novelty,
            place=observation.location,
            result=self.last_result,
            **({"quiet": True} if journey_quiet else {}),
        )
        journey_line = self.journeys.line() if self.journeys.shown_now(getattr(observation, "free", None)) else None
        journey_log = self.journeys.log()
        journey_log.update(shown=bool(journey_on and journey_line), quiet=journey_quiet)
        journey_log["held_notice"] = list(status.held) or None
        self._journey_held += bool(status.held)
        stalls = [e for e in (AREA, ESCALATION) if e in status.events]
        if stalls:   # a stall begins: the game this prompt showed is a start worth keeping (WP5.9)
            words = {AREA: "an area notice", ESCALATION: "an escalation"}
            self._core_moments.append(SaveMoment(
                STALL, f"a stall: {' and '.join(words[e] for e in stalls)} fired at turn {turn}", "before", limited=True))
        escalation, kept_goals, plan, plan_missing = self._escalation(status, turn)
        if "help" in status.events:
            hint, intervention = self._ask_for_help(turn, status.turns_since_progress, hint, intervention)
        # The hints the model is shown this turn: the one just given and any earlier one still in its
        # ``prompt.hint_turns`` (a hint carried from a checkpoint a trial resumed from is logged as given now).
        if hint:
            self._active_hints.append(_ActiveHint(turn, hint, turns=self._carried_hint_turns,
                                                  places=self._carried_hint_places))
            self._carried_hint_turns, self._carried_hint_places = None, ()
        hint, hints_shown, inherited = self._hints_for_prompt(turn, observation.location)
        for text in inherited:
            self.trial.log_intervention(turn, "hint", text)
            if intervention is None:
                intervention = Intervention("hint", text)
        step_info, step_text = self._step_before_prompt(turn, observation, hints_shown)

        # What the model has not tried here goes with the area notice only (build_prompt checks the switches).
        area_fired = "area" in status.events
        untried_now = observation.untried_text
        if self.config.help.pathfinder and observation.untried_reach_text is not None:
            untried_now = observation.untried_reach_text  # only what can be walked to, nearest by walk
        area_untried = untried_now if area_fired or escalation is not None else None
        # Blocked on most of the last few turns: remind the model that walks find the way (build_prompt
        # shows it only with pathfinder and loop_detection on; the rule runs whatever the switches say).
        blocked_turns = self.walk_reminder.check(turn)
        reminder_shown = bool(blocked_turns) and self.config.help.pathfinder and self.config.help.loop_detection
        self.walk_reminders_shown += reminder_shown
        # The last model turn took the player to another place: a goal may be finished (build_prompt asks).
        place_changed = (self._last_location is not None and observation.location is not None
                         and observation.location != self._last_location)
        self._last_location = observation.location
        self.adapter_text = self.adapter.prompt_text()
        goal_notes = self._goal_notes()
        place_spots = self._place_spots(observation.location)   # as the goal notes, for the place notes (WP8.59)
        game_knowledge = self._game_knowledge()   # asked every turn, shown under help.game_knowledge (WP8.33)
        battle_record = self._battle_record(turn)  # asked every turn, shown under help.battle_record (WP8.45)
        catch_facts = self._catch_facts(turn)      # asked every turn, shown under help.catch_facts (WP8.53)
        remedy = self._remedy_record(turn)         # asked every turn, shown under help.remedy_record (WP8.55)
        move_rec = self._move_record(turn)         # asked every turn, shown under help.move_record (WP7.91)
        progress = self._progress_record(turn)     # asked every turn, shown under help.progress_record (WP8.60)
        obstacles = self._obstacle_record(turn)    # asked every turn, shown under help.obstacle_record (WP7.90)
        said = self._said_before_prompt(turn)      # computed every turn, shown under help.said_vs_pressed (WP8.54)
        said_line = said.get("line") if said else None
        said_shown = bool(said_line and getattr(self.config.help, "said_vs_pressed", False)
                          and self.config.help.action_feedback)
        matchup, matchup_shown = self._matchup(observation, battle_record, catch_facts)   # WP8.52: every decision
        if matchup_shown and game_knowledge is not None:
            game_knowledge = self._game_knowledge(foe_line=False)   # the matchup line replaces the ledger's
        goal_tie = self._goal_tie()               # asked every turn, shown under help.goal_tie (WP8.46)
        # The explore action (help.explore_action): offered on a turn that shows a stuck notice (the
        # nudge, an area notice or an escalation: all in status.nudge or the escalation) and a few after.
        explore_on = self.config.help.explore_action
        explore_info: dict[str, Any] | None = None
        explore_offer: int | None = None
        self._explore_offered = False
        if explore_on:
            offered, left, opened = self.explore_window.begin(bool(status.nudge) or escalation is not None)
            self._explore_offered = offered
            explore_offer = left if offered else None
            explore_info = {"offered": offered, "turns_left": left if offered else 0, "opened": opened,
                            "sent": False, "used": False}
        test_info, test_text = self._claim_test_turn(turn, observation, bool(status.nudge) or escalation is not None)
        sheet_info = self._character_step(turn, observation)   # help.character: before the first prompt only
        tips_now = self.tips.shown_at(observation.location)   # config and operator tips for this place (WP8.29)
        self._monologue_ask(status, observation, place_changed)   # a monologue level's ask, if any
        self._moment_asked, self._pending_moment = self._pending_moment, None   # asked in knowledge_notice
        # The model's negative route claims (WP8.38): found and logged whatever claim_check says; build_prompt
        # shows their lines only under the switch. Asks the adapter's optional, read-only claim_evidence.
        claims = self._claim_checker(turn) if self.knowledge is not None else None
        prompt = build_prompt(
            self.config,
            self.adapter_text,
            observation,
            f"{self.feedback or ''} {said_line}".strip() if said_shown else self.feedback,
            self.history,
            self.notes,
            nudge=status.nudge,
            hint=hint,
            seen_text=self.seen_text,
            untried=area_untried,
            knowledge=self.knowledge,
            recall=self.recall,
            knowledge_notice=self.knowledge_notice,
            operator_note=operator_note,
            blocked_turns=blocked_turns,
            turn=turn,
            place_changed=place_changed,
            area_notice=area_fired,
            escalation=escalation,
            plan=plan,
            plan_missing=plan_missing,
            goal_notes=goal_notes, place_spots=place_spots, entries_note=self._entries_note,
            memory_feedback=self.feedback if said_shown else None,   # memory matched without the said line
            explore_offer=explore_offer,
            tips=[e.tip for e in tips_now],
            recaps=recap_section_lines(self.recap.recaps, self.config.prompt.recap_source,
                                       self.config.prompt.recap_entries),
            game_knowledge=game_knowledge,
            step_text=step_text,
            claims=claims,
            claim_test_offer=test_text,
            battle_record=battle_record.get("facts_text") if battle_record else None,
            goal_tie=goal_tie["line"] if goal_tie else None,
            journey=journey_line,
            catch_facts=catch_facts,
            remedy=remedy.get("line") if remedy else None,
            progress=progress,
            obstacles=obstacles,
            matchup=matchup,
            move_record=move_rec.get("lines") if move_rec else None,
        )
        moved = self._entries_shown(prompt, turn, self.recall)
        self._matchup_line = matchup["line"] if matchup_shown and matchup is not None else None   # WP8.52
        self.recall = ()
        self.knowledge_notice = None
        self._commit_clue()
        # The notice of this turn as the model is shown it under loop_detection: an escalation replaces the nudge.
        nudge = status.nudge
        if escalation is not None:
            nudge = escalation_text(self.config, escalation, self.knowledge, turn, plan, plan_missing)

        record = TurnRecord(
            turn=turn,
            time=now_iso(),
            frame=self.frames,
            mode=observation.mode,
            prompt=prompt.text,
            reply_raw="",
            facts=observation.facts,
            stuck_level=status.level,
            nudge=nudge,
            intervention=intervention,
        )
        record.extra["stuck"] = status.to_dict()
        record.extra["journey"] = journey_log  # logged whatever journey says (WP8.47); "after" added after the act
        if step_info is not None:
            record.extra["step"] = step_info  # help.intent: the step, its age, what was shown; changes added later
        built = self.recap.take_unlogged()
        if built:  # the recaps built since the last record, logged whatever the switches say (WP8.34)
            record.extra["recap"] = {"built": built, "shown": bool(getattr(self.config.help, "recap", False)),
                                     "source": self.config.prompt.recap_source}
        if explore_info is not None:
            record.extra["explore"] = explore_info  # filled in after the act (see _note_explore)
        if test_info is not None:
            record.extra["claim_test"] = test_info  # filled in after the act (see _note_claim_test)
        if self.config.help.goal_ladder:
            record.extra["story_mark"] = self._ladder_mark
            if woken:
                record.extra["waiting_woken"] = woken
        if escalation is not None:  # logged whatever the switches say
            record.extra["escalation"] = {
                **escalation.to_dict(), "kept_goals": kept_goals, "text": nudge,
                "shown": self.config.help.loop_detection,
                "plan": None if plan is None else plan.to_json(), "plan_missing": plan_missing,
            }
        if area_fired or escalation is not None:
            record.extra["untried_text"] = observation.untried_text  # logged whatever the switches say
            record.extra["untried_reach_text"] = observation.untried_reach_text
        if blocked_turns:
            record.extra["walk_reminder"] = {"blocked": blocked_turns[0], "of": blocked_turns[1], "shown": reminder_shown}
        if hints_shown:
            record.extra["hints_shown"] = hints_shown  # logged whatever the switches say
        if self.tips.entries:  # only while there is a tip: records of runs without tips are as before
            record.extra["tips_shown"] = [_tip_shown(e) for e in tips_now]
        if ops:
            record.extra["operator"] = ops  # what the operator did before this turn, in order
        if operator_note:
            record.extra["operator_note"] = operator_note
        if op_changes:
            record.extra["knowledge"] = {"changes": op_changes, "recall": [], "notice": None}
        if moved:   # prompt.knowledge_full "archive": entries that came back for this prompt, and what they put away
            known = record.extra.setdefault("knowledge", {"changes": [], "recall": [], "notice": None})
            known["changes"] = [*known["changes"], *(c.to_json() for c in moved)]
        if sheet_info is not None:
            record.extra["character_sheet"] = sheet_info  # the whole call: prompt, reply, seeds, tokens
            if sheet_info.get("change"):  # the sheet as a memory change, first among this turn's
                known = record.extra.setdefault("knowledge", {"changes": [], "recall": [], "notice": None})
                known["changes"] = [sheet_info["change"], *known.get("changes", [])]
        if place_changed:
            record.extra["place_changed"] = True  # logged whatever the switches say
        stale = self._stale_goals(turn)
        if stale:
            record.extra["stale_goals"] = stale  # goals at least prompt.goal_stale_turns old, whatever the switches say
        record.extra["dialog_text"] = observation.dialog_text
        record.extra["location"] = observation.location
        record.extra["episode"] = observation.episode
        record.extra["explored_text"] = observation.explored_text  # logged whatever exploration_map says
        record.extra["explored_reach_text"] = observation.explored_reach_text
        record.extra["map_memory_text"] = observation.map_memory_text  # logged whatever the switches say
        record.extra["target_text"] = observation.target_text
        if observation.ledger is not None:  # logged whatever local_ledger says (WP7.81); only where it differs
            keys = ("target_text", "untried_text", "untried_reach_text") if area_fired or escalation is not None else ("target_text",)
            record.extra["ledger"] = {"why": observation.ledger["why"], "shown": bool(self.config.help.local_ledger),
                                      **{k: observation.ledger[k] for k in keys},
                                      "plain": {k: getattr(plain, k) for k in keys}}
        record.extra["route_text"] = observation.route_text  # logged whatever visit_record says
        if goal_notes:
            record.extra["goal_notes"] = goal_notes  # logged whatever goal_check says
        if place_spots:
            record.extra["place_spots"] = place_spots  # likewise
        if claims is not None and claims.found:
            record.extra["claims"] = claims.to_json()  # logged whatever claim_check says (WP8.38)
        if claims is not None and claims.persons:
            record.extra["person_notes"] = claims.persons   # logged whatever person_check says (WP7.74)
        record.extra["events_text"] = observation.events_text  # logged whatever event_log says
        record.extra["asked_text"] = observation.asked_text  # logged whatever asked_line says
        if game_knowledge is not None:
            record.extra["game_knowledge"] = game_knowledge  # logged whatever game_knowledge says (WP8.33)
        if battle_record is not None:  # logged whatever battle_record says (WP8.45); only on turns with lines
            record.extra["battle_record"] = {
                "lines": battle_record["lines"], "goal": battle_record.get("goal"),
                "shown": bool(getattr(self.config.help, "battle_record", False) and self.config.help.ram_facts
                              and self.config.help.knowledge_base)}
        # --- WP8.53 to WP8.55: logged whatever the switches say ---
        if catch_facts is not None:
            record.extra["catch_facts"] = {
                k: catch_facts.get(k) for k in ("lines", "cases", "goals", "foe", "party", "screen")}
            record.extra["catch_facts"]["shown"] = shown_catch_facts(self.config, catch_facts) is not None
        if remedy is not None:
            record.extra["remedy_record"] = {**remedy, "shown": bool(
                remedy.get("line") and getattr(self.config.help, "remedy_record", False) and self.config.help.ram_facts)}
        if move_rec is not None:                    # WP7.91: logged whatever the switch says; only on its screens
            record.extra["move_record"] = {k: move_rec.get(k) for k in ("lines", "member", "nick", "to_learn",
                                                                        "screen", "scope")}
            record.extra["move_record"]["shown"] = bool(getattr(self.config.help, "move_record", False)
                                                        and self.config.help.ram_facts and self.config.help.dialog_text)
        if progress is not None:                    # WP8.60: logged whatever the switch says
            record.extra["progress_record"] = {**progress, "shown": bool(progress_sections(self.config, progress))}
        if obstacles is not None:                   # WP7.90: logged whatever the switches say
            record.extra["obstacle_record"] = {**obstacles, "shown": obstacle_section(self.config, obstacles) is not None,
                                               "contrast_shown": bool(obstacles.get("contrast")) and bool(
                                                   getattr(self.config.help, "obstacle_contrast", False))
                                               and obstacle_section(self.config, obstacles) is not None}
        if said is not None:
            record.extra["said_vs_pressed"] = {"prompt": {**said, "shown": said_shown}}
        # --- end WP8.53 to WP8.55 ---
        if matchup is not None:  # logged whatever matchup_record says (WP8.52); only at decision readings
            record.extra["matchups"] = {**{k: v for k, v in matchup.items() if k != "after"},
                                        "rendered": matchup_shown, "section": "facts" if matchup_shown else None}
        if goal_tie is not None:  # logged whatever goal_tie says (WP8.46); only on turns with a line
            record.extra["goal_tie"] = {**goal_tie, "shown": shown_goal_tie(self.config, goal_tie["line"]) is not None}
        team, opposing = _members(observation.team), _members(observation.opposing)
        record.extra["team"] = team  # for the watch window and viewer; never in the prompt
        record.extra["opposing"] = opposing
        hud = _hud(getattr(observation, "hud", None))
        if hud is not None:
            record.extra["hud"] = hud  # the web viewer's place panel (WP8.32); never in the prompt
        self._icons_for(observation.team, observation.opposing, _hud_badges(getattr(observation, "hud", None)))
        self.notify(
            "turn_start",
            turn=turn,
            mode=observation.mode,
            location=observation.location,
            facts_text=observation.facts_text,
            dialog_text=observation.dialog_text,
            map_text=observation.map_text,
            explored_text=observation.explored_text,
            team=team,
            opposing=opposing,
            hud=hud,
            stuck_level=status.level,
            nudge=nudge,
            hint=hint,
            hints=self._hints_payload(hints_shown),
            **self._tips_payload(observation.location),
            goals=list(self.knowledge.goals) if self.knowledge is not None else [],
            knowledge=(
                {
                    "goals": list(self.knowledge.goals),
                    "entries": [{"name": e.name, "text": e.text} for e in self.knowledge.entries],
                    **self._side_goals_payload(),
                    **self._pinned_payload(),
                    **self._set_aside_payload(),
                    **self._character_payload(),
                }
                if self.knowledge is not None
                else None
            ),
            **self._side_goals_payload(),
        )

        if prompt.spans:
            record.extra["prompt_sections"] = [dict(s) for s in prompt.spans]  # where each part lies (WP8.35, the console)
        if prompt.said_here:
            record.extra["said_here"] = [c.to_json() for c in prompt.said_here]  # "What you said here before"
        if self._moment_asked:
            record.extra["moment_asked"] = self._moment_asked
        parsed = self._ask_model(turn, prompt.messages, record)
        self._count_hint_shows(record, hints_shown)
        self._count_step_show(record)
        self._count_tip_shows(turn, record, tips_now, observation.location)
        if parsed is not None and self.knowledge is not None and getattr(self.config.help, "character", False):
            said = record.extra.get("comment")
            if (isinstance(said, dict) and isinstance(said.get("text"), str) and said["text"]
                    and said.get("held") is None):
                self.knowledge.note_said(turn, observation.location, said["text"],   # kept by checkpoints (WP8.22)
                                         actions_text(parsed.presses))   # what ran right after it (WP8.66)

        reflect_label: str | None = None
        journey_info: Any = None   # the act's ActResult.journey (WP8.47)
        if parsed is None:
            record.skipped = True
            self.result.skipped_turns += 1
            self.last_skipped = True
            self.last_actions = None
            self.last_result = None
            reason = record.invalid_reason or "no reply"
            # A server that did not answer is not the model's fault, and the line says so; a reply that
            # was not JSON alone says what to do. The history shows the turn the same way.
            # A reply that was one object with a syntax error says where (reply.json_problem).
            switches = self._reply_switches()   # the diagnosis parses as the turn did (WP8.58)
            self.feedback = skipped_turn_text(reason, reply=record.reply_raw, switches=switches,
                                              thinking=record.thinking)
            self.seen_text = ()  # nothing was pressed, so nothing new went by
            record.feedback = self.feedback
            self.history.add(HistoryEntry.skipped_turn(turn, skip_reason(reason, record.reply_raw, switches, record.thinking),
                                                       episode=observation.episode))
        else:
            if self.knowledge is not None:
                self._apply_knowledge(turn, parsed, record, observation)
            # The one help switch that reaches the adapter. Every other switch only
            # decides what the prompt shows; this one is help that acts (the adapter
            # pages through text on the model's behalf), so the adapter has to be told.
            # The pathfinder acts too, but its switch is applied when the reply is parsed:
            # the adapter gets walk_to items only when it is on.
            # walk_around is help that acts as well, so the adapter is told when it is on.
            # explore_action is help that acts too: the adapter is told whether it is offered now.
            # claim_test is help that acts too: the adapter is given the open offer's target, or False.
            result = self._act(turn, "model", parsed.presses, self.config.help.auto_advance_text,
                               walk_around_for(self.config), self._explore_offered if explore_on else None,
                               (self._claim_test_target or False) if test_info is not None else None)
            self.frames += result.frames
            shown = self._with_blocked_note(result.feedback, result.blocked_note, result)
            if explore_info is not None:
                shown = self._note_explore(explore_info, parsed.presses, result, shown)
            if test_info is not None:
                shown = self._note_claim_test(test_info, parsed.presses, result, shown, turn)
            if parsed.presses_cut is not None:
                asked, used = parsed.presses_cut
                dropped = actions_text(parsed.presses_dropped)
                shown = f"{shown} {presses_cut_text(asked, used, dropped)}".strip()  # in the history line too
            if parsed.recall_cut is not None:
                shown = f"{shown} {recall_cut_text(*parsed.recall_cut)}".strip()   # WP8.56
            clue = getattr(result, "clue_note", None)
            # The clue (WP8.39) goes with this result only: the history keeps the line without it.
            self.feedback = f"{shown} {clue}".strip() if clue and getattr(self.config.help, "clues", False) else shown
            # Its repeat record is written when a prompt shows this feedback (WP8.42), not when it was matched.
            self._clue_pending = None
            if clue and self.feedback != shown and isinstance(result.clues, dict):
                trigger = getattr(result, "clue_trigger", None) or {}
                self._clue_pending = (self.feedback, str(result.clues.get("blocker") or ""),
                                      list(result.clues.get("shown") or ()), int(trigger.get("now") or 0))
            self.seen_text = tuple(result.seen_text)
            self.last_skipped = False
            self.last_actions = describe_presses(parsed.presses)
            self.last_result = result.feedback
            self.walk_reminder.played(result.stop_event)
            self._said_after_act(turn, parsed.reasoning, record)   # WP8.54
            journey_info = getattr(result, "journey", None)
            moment = getattr(result, "moment", None)
            moments = tuple(getattr(result, "moments", None) or ())
            level = _monologue.level_of(self.config)
            if moment:
                record.extra["moment"] = moment   # logged whatever the switches say
                if level == _monologue.DEFAULT:
                    self._pending_moment = moment
                    self.knowledge_notice = _join_notices(self.knowledge_notice, [MOMENT_ASK.format(moment=moment)])
            if moments:
                record.extra["moments"] = [m.to_json() for m in moments]   # logged whatever the switches say
            if level is not None and level != _monologue.DEFAULT:
                self._pending_act = (moments, bool(result.seen_text), observation.episode is not None)
            comment_info = record.extra.get("comment")
            repeat = comment_info.get("same_as_turn") if isinstance(comment_info, dict) and comment_info.get("repeated") else None
            self.history.add(HistoryEntry.from_act(turn, parsed.presses, replace(result, feedback=shown),
                                                   comment=None if self._comment_held(record) else parsed.comment,
                                                   episode=observation.episode,
                                                   comment_repeat=repeat, reasoning=parsed.reasoning))
            record.actions = tuple(parsed.presses)  # the actions that were played: a reply over the limit is cut
            record.presses_requested = result.requested if parsed.presses_cut is None else parsed.presses_cut[0]
            if parsed.presses_cut is not None:
                record.extra["presses_cut"] = {"asked": parsed.presses_cut[0], "used": parsed.presses_cut[1],
                                               **({"dropped": actions_text(parsed.presses_dropped)}
                                                  if parsed.presses_dropped else {})}
            if parsed.split_items:
                record.extra["actions_split"] = list(parsed.split_items)  # walk + button items, played as two actions
            if parsed.recall_moved:
                record.extra["recall_moved"] = list(parsed.recall_moved)  # recall items sent as actions (WP2.24)
            if parsed.recall_cut is not None:
                record.extra["recall_cut"] = {"sent": parsed.recall_cut[0], "kept": parsed.recall_cut[1]}
            record.executed = tuple(result.executed)
            record.stop_event = result.stop_event
            record.feedback = result.feedback
            record.extra["seen_text"] = list(result.seen_text)
            record.extra["act_frames"] = result.frames
            record.extra["settle_capped"] = result.settle_capped
            details = dict(result.details or {})
            transcript = details.pop("transcript", None)      # WP8.52: the act's battle boxes, logged on their own
            record.extra["act_details"] = details if transcript is not None else result.details
            if transcript is not None:
                record.extra["transcript"] = transcript
            if result.blocked_note is not None:
                record.extra["blocked_note"] = result.blocked_note  # logged whatever the switches say
            if result.visit_note is not None:
                record.extra["visit_note"] = result.visit_note  # logged whatever visit_record says
            if getattr(result, "clues", None) is not None:
                record.extra["clues"] = {**result.clues, "note": result.clue_note,
                                         "shown_to_model": bool(result.clue_note and getattr(self.config.help, "clues", False))}
            if result.reflect:
                record.extra["reflect"] = result.reflect
                reflect_label = result.reflect
            if parsed.note:
                parsed, examples, told = without_examples(parsed) if self.knowledge is None else (parsed, [], None)
                if examples:
                    record.extra["examples_dropped"] = examples
                    self.feedback = f"{self.feedback or ''} {told}".strip()
            if parsed.note:
                stored = self.notes.add(parsed.note, turn, observation.location)
                record.note = None if stored is None else stored.text

        journey_changes = self.journeys.after_turn(turn, journey_info)
        if journey_changes:
            journey_log["after"] = journey_changes
        if explore_info is not None:
            self.explore_window.end(bool(explore_info["used"]))
        if test_info is not None:
            # a turn the player was not free to walk on (a battle, a menu, text) does not use the offer up, nor
            # one whose test walked and was stopped on the way (by a battle, say): it may be sent again
            interrupted = bool(test_info.get("used")) and not test_info.get("done")
            self.claim_tests.end(bool(test_info.get("done")),
                                 counted=getattr(observation, "free", None) is not False and not interrupted)
        record.milestones_new = self._note_milestones(turn)
        save_request = self.operator.take_save()
        if save_request is not None:
            self._manual_save(turn, save_request, record)
        if self.config.help.reflection:
            self._remember_turn(record, observation.dialog_text)
            self._maybe_hold_for_reflection(
                record, observation.screenshot, reflect_label,
                area=self.config.stuck.area_turns if area_fired and self.config.help.loop_detection else 0,
                untried=area_untried,
                escalation=escalation if self.config.help.loop_detection else None,
                plan=plan,
                plan_missing=plan_missing,
            )
        if self.pending is None or self.pending.record is not record:
            self._log(record, observation.screenshot)
        end_team, end_opposing = observation.team, observation.opposing
        team_now = getattr(self.adapter, "team_now", None)
        if team_now is not None:
            try:
                end_team, end_opposing = team_now()  # RAM reads only: what the window shows after the presses
            except Exception:
                pass
        end_hud = self._hud_now(getattr(observation, "hud", None))
        self._icons_for(end_team, end_opposing, _hud_badges(end_hud))
        self.notify(
            "turn_end",
            turn=turn,
            skipped=record.skipped,
            feedback=record.feedback,
            stop_event=record.stop_event,
            executed=[action_json(b) for b in record.executed],
            seen_text=list(record.extra.get("seen_text", [])),
            milestones_new=list(record.milestones_new),
            milestones=list(self.result.milestones),
            frames=self.frames,
            team=_members(end_team),
            opposing=_members(end_opposing),
            hud=_hud(end_hud),
        )

        for name in record.milestones_new:
            self._checkpoint(self.trial.checkpoint_path(milestone=name), turn, "milestone")
        if not self._judge() and self.model_errors_in_a_row >= MAX_CONSECUTIVE_MODEL_ERRORS:
            self.result.end_reason = "error"
            self.result.error = f"the model server failed on {self.model_errors_in_a_row} turns in a row"
        free = self._event_checkpoints(turn)
        if self.rolling_checkpoint:
            self._latest(turn)
            self.event_saves.after_latest(turn, free)

    # ---------------------------------------------------------------- model

    @staticmethod
    def _note_explore(info: dict[str, Any], presses: Sequence[Action], result: ActResult, shown: str) -> str:
        """Under ``explore_action``: fill the turn's ``extra["explore"]`` from the act (sent, used, the
        target's line and class, the walk's outcome) and return the feedback the model is shown: with,
        for an explore sent on a turn it was not offered, the sentence saying when it is offered (the
        record keeps the adapter's line)."""
        info["sent"] = any(isinstance(p, Explore) for p in presses)
        walk = result.explore if isinstance(result.explore, dict) else None
        if walk is not None:
            info["used"] = bool(walk.get("used"))
            info["outcome"] = walk.get("outcome")
            info["target"] = walk.get("target")
            info["kind"] = walk.get("kind")
            info["walk"] = walk
        # The first explore of the act was not offered (a second one after an explore that walked is the
        # adapter's to word); an adapter that says nothing of it is judged by its stop event.
        unavailable = (walk.get("outcome") == "unavailable" if walk is not None
                       else result.stop_event == "explore_unavailable")
        if info["sent"] and unavailable:
            shown = f"{shown} {EXPLORE_UNAVAILABLE_TEXT}".strip()
        return shown

    def _journey_here(self) -> dict[str, Any] | None:
        """The adapter's optional, read-only ``journey_from_here`` for the open journey (WP8.47), or None (no
        journey, no such method, or it failed: the journey keeps the last result's words)."""
        j = self.journeys.journey
        ask = getattr(self.adapter, "journey_from_here", None)
        if j is None or not callable(ask):
            return None
        try:
            here = ask(j.to)
        except Exception:  # noqa: BLE001 - a journey line is help, never a reason to lose the turn
            return None
        return here if isinstance(here, dict) else None

    # ------------------------------------------------------------ claim's test

    def _claim_checker(self, turn: int) -> ClaimChecker:
        """The claim checker of one prompt, with what each claim's test showed (``claim_test``) to add to its
        line; with the switch off it carries none, so the lines are as before."""
        claims = ClaimChecker(getattr(self.adapter, "claim_evidence", None))
        claims.person, claims.now = getattr(self.adapter, "person_evidence", None), turn   # WP7.74
        clock = getattr(self.adapter, "act_clock", None)
        if claims.person is not None and callable(clock):
            try:
                claims.clock = int(clock())
            except Exception:  # noqa: BLE001 - an adapter's fault never fails the turn
                claims.clock = None
            if claims.clock is not None:
                self._act_clocks.setdefault(turn, claims.clock)
            claims.clocks = self._act_clocks
        if getattr(self.config.help, "claim_test", False):
            claims.verdicts = self.claim_tests.verdicts(turn)
        return claims

    def _claim_test_turn(self, turn: int, observation: Observation,
                         notice: bool) -> tuple[dict[str, Any] | None, str | None]:
        """Under ``claim_test`` (WP8.43): open an offer on a notice turn of a stall window that has had none (the
        first negative route claim of the knowledge base, ``claims.candidates_for_test``, not offered in the last
        ``prompt.claim_test_cooldown`` turns, for which the adapter's ``claim_test_offer`` names something to
        test), and say whether one is open on this turn. Returns ``(extra["claim_test"], the offer's sentence)``;
        (None, None) with the switch off. The sentence is shown only while the player is free to walk."""
        self._claim_test_target = None
        if not getattr(self.config.help, "claim_test", False):
            return None, None
        w = self.claim_tests
        may, opened = w.begin(notice, turn)
        made = False
        if may and self.knowledge is not None:
            made = self._open_claim_test(turn, observation)
        free = getattr(observation, "free", None) is not False
        info: dict[str, Any] = {"offered": False, "opened": opened, "made": made, "sent": False, "used": False}
        if w.offer is None or not w.open_now:
            return info, None
        o = w.offer
        info.update(claim={"in": o.get("where"), "key": o.get("key"), "text": o.get("claim")},
                    target=o.get("target"), offer_turn=o.get("turn"))
        if not made and not self._claim_still_held(o, observation):
            w.offer, w.left = None, 0       # rewritten, taken off, or no longer shown under these switches (WP8.49)
            info["closed"] = "claim_changed"
            return info, None
        if not free:
            return info, None
        if not made and not self._refresh_claim_test(o):
            w.offer, w.left = None, 0       # what it named has been examined since, or no used way leads there now
            info["closed"] = "nothing_left"
            return info, None
        info["target"] = o.get("target")
        text = claim_test_offer_text(str(o.get("where")), str(o.get("key")), str(o.get("claim")), str(o.get("what")),
                                     str(o.get("reached")), w.turns_left)
        self._claim_test_target = o.get("target") if isinstance(o.get("target"), dict) else None
        info.update(offered=self._claim_test_target is not None, turns_left=w.turns_left, text=text)
        return info, text if self._claim_test_target is not None else None

    def _open_claim_test(self, turn: int, observation: Observation) -> bool:
        """Ask the adapter about each claim in turn until one can be tested; open the offer for it."""
        ask = getattr(self.adapter, "claim_test_offer", None)
        if ask is None:
            return False
        for c in self._claim_candidates(observation):
            if not self.claim_tests.may_offer(c.identity, turn):
                continue
            try:
                found = ask(c.text, written=c.written, about=c.about)
            except Exception:  # noqa: BLE001 - an adapter's fault never fails the turn
                found = None
            if _usable_offer(found):
                self.claim_tests.open({"where": c.where, "claim": c.claim, "text": c.text, "written": c.written,
                                       "about": c.about, "what": found["what"], "reached": found["reached"],
                                       "target": found["target"]}, c.key, turn, c.identity)
                return True
        return False

    def _claim_candidates(self, observation: Observation) -> list:
        """The claims a test may be offered for: only from what this run's switches show (WP8.49)."""
        help_ = self.config.help
        return candidates_for_test(self.knowledge, observation.location, side_goals=bool(help_.side_goals),
                                   place_notes=bool(help_.place_notes))

    def _claim_still_held(self, offer: dict[str, Any], observation: Observation) -> bool:
        """The open offer's claim is still one the knowledge base holds and the prompt shows, in the same words
        and place (WP8.49): an entry rewritten under the same name, a goal taken off, a note on a place left or
        a list whose switch is now off ends the offer (also one restored from ``.loop.json``)."""
        if self.knowledge is None:
            return False
        ident = _offer_identity(offer)
        return any(c.identity == ident for c in self._claim_candidates(observation))

    def _refresh_claim_test(self, offer: dict[str, Any]) -> bool:
        """An offer shown again on a later turn says what the game shows from where the player is now: the adapter
        is asked about the claim again (the player may have walked, or a test stopped by a battle may have taken
        them part of the way). False when it names nothing any more; the new answer replaces the words and the
        target, keeping the first answer's ``seen`` (the tiles seen when the offer was made, against which the
        verdict judges new ground) while the target is on the same map."""
        ask = getattr(self.adapter, "claim_test_offer", None)
        if ask is None or not isinstance(offer.get("text"), str):
            return True                        # an offer saved before the claim's words were kept: as it was
        try:
            found = ask(offer["text"], written=offer.get("written"), about=offer.get("about"))
        except Exception:  # noqa: BLE001 - an adapter's fault never fails the turn
            return True
        if not _usable_offer(found):
            return False
        old, new = offer.get("target") or {}, dict(found["target"])
        if "seen" in old and old.get("key") == new.get("key"):
            new["seen"] = old["seen"]
        offer.update(what=found["what"], reached=found["reached"], target=new)
        return True

    def _note_claim_test(self, info: dict[str, Any], presses: Sequence[Action], result: ActResult, shown: str,
                         turn: int) -> str:
        """Under ``claim_test``: fill the turn's ``extra["claim_test"]`` from the act, keep what the test showed for
        the claim's line, and return the feedback the model is shown: with, for a test sent with no offer open,
        the sentence saying when one is offered (the record keeps the adapter's line)."""
        info["sent"] = any(isinstance(p, ClaimTest) for p in presses)
        walk = getattr(result, "claim_test", None)
        walk = walk if isinstance(walk, dict) else None
        if walk is not None:
            info["used"] = bool(walk.get("used"))
            info["done"] = bool(walk.get("done"))
            info["outcome"] = walk.get("outcome")
            info["verdict"] = walk.get("verdict")
            info["walk"] = walk
            offer = self.claim_tests.offer
            if info.get("offered") and offer is not None and isinstance(walk.get("verdict"), str) and walk["verdict"]:
                self.claim_tests.note_verdict(_offer_identity(offer), turn, walk["verdict"])
        unavailable = (walk.get("outcome") in ("unavailable", "again") if walk is not None
                       else result.stop_event == "test_unavailable")
        if info["sent"] and unavailable and not info.get("offered"):
            shown = f"{shown} {TEST_UNAVAILABLE_TEXT}".strip()
        elif info.get("offered") and info.get("used") and not info.get("done"):
            shown = f"{shown} {TEST_AGAIN_TEXT}".strip()   # the offer stays open over the battle that stopped it
        return shown

    def _with_blocked_note(self, feedback: str, note: str | None, result: ActResult | None = None) -> str:
        """The feedback the model sees: the adapter's line, plus what stood in the way of a
        blocked move, only when ``action_feedback`` and ``tile_grid`` are both on (the note
        names the tile the text map shows; the record keeps the adapter's line as it was).
        With ``visit_record`` and ``action_feedback`` on, the act's visit note follows, and the
        sentence of the blocked note it says better (``visit_note_replaces``) is left out."""
        help_ = self.config.help
        visit = result.visit_note if result is not None and help_.visit_record and help_.action_feedback else None
        if visit and note and result.visit_note_replaces:
            note = " ".join(note.replace(result.visit_note_replaces, " ").split()) or None
        if note and help_.action_feedback and help_.tile_grid:
            feedback = f"{feedback} {note}"
        if visit:
            feedback = f"{feedback} {visit}".strip()
        return feedback

    def _complete_through_outage(self, turn: int, attempt: int, messages, schema, calls: list[dict[str, Any]],
                                 thinking: str | None = None):
        """One play call. With ``model.outage_wait_s`` above 0, a call the server failed is
        tried again with the same seed (so the turn comes out as it would have) after a wait
        that grows from 10 to 60 seconds, until it answers or that much time has gone by since
        the first failure. Each failed try is listed in ``calls`` with the wait that followed.
        A request the server refuses (HTTP 4xx) and a config error are raised at once. The
        waiting never steps the emulator and ends when the run is asked to stop or the operator's
        ``quit`` is queued (a person who closed the model's program would wait half an hour for it;
        the turn is then skipped and the quit saves and stops as always). ``thinking``
        (None: the configured level) is passed to the model only when it is set."""
        limit = self.config.model.outage_wait_s
        seed = call_seed(self.seed, turn, attempt)
        waited, delay = 0.0, OUTAGE_FIRST_WAIT_S
        extra = {} if thinking is None else {"thinking": thinking}
        while True:
            began = time.monotonic()
            try:
                return self.model.complete(messages, seed=seed, schema=schema, **extra)
            except ModelError as exc:
                waited += time.monotonic() - began
                refused = exc.kind == "config" or (exc.kind == "http" and exc.status is not None and 400 <= exc.status < 500)
                if refused or waited >= limit or self.should_stop() or quit_waiting(self.operator.dir):
                    raise
                pause = min(delay, limit - waited)
                calls.append({"error": exc.as_record(), "retry_after_s": pause})
                self.notify("model_error", turn=turn, attempt=attempt, kind=exc.kind, message=exc.message, retry_in_s=pause)
                print(f"[harness] turn {turn}: the model server failed ({exc.kind}: {exc.message}); "
                      f"trying again in {pause:.0f} s ({waited:.0f} of {limit:.0f} s of waiting used)", file=sys.stderr)
                slept = 0.0
                while slept < pause and not self.should_stop() and not quit_waiting(self.operator.dir):
                    step = min(1.0, pause - slept)
                    self.sleep(step)
                    slept += step
                waited += pause
                delay = min(delay * 2, OUTAGE_MAX_WAIT_S)

    def _reply_switches(self) -> dict[str, bool]:
        """The switches a turn's reply is parsed with (``parse_reply``'s keywords); the skipped-turn
        diagnostics (``reply.reply_problem``) use the same ones (WP8.58)."""
        return {
            "knowledge": bool(self.config.help.knowledge_base),
            "commentary": bool(self.config.help.commentary),
            "side_goals": bool(self.config.help.side_goals),
            "pathfinder": bool(self.config.help.pathfinder),
            "place_notes": bool(self.config.help.place_notes),
            "menu_choice": bool(self.config.help.menu_choice),   # help that acts: a choose is parsed only with it on
            "explore": bool(self.config.help.explore_action),    # parsed whenever the switch is on; offered in the window
            "character": bool(getattr(self.config.help, "character", False)),
            "naming": bool(self.config.help.naming),              # help that acts: a type is parsed only with it on
            "turn_action": bool(getattr(self.config.help, "turn_action", False)),   # help that acts: as naming (WP7.82)
            "intent": self.steps is not None,                     # help.intent: a step is parsed only with it on
            "claim_test": bool(getattr(self.config.help, "claim_test", False)),   # parsed whenever the switch is on
        }

    def _ask_model(self, turn: int, messages: list[dict[str, Any]], record: TurnRecord) -> ParsedReply | None:
        """Call the model, retrying once on an invalid reply. Fills the record's
        reply fields and returns the parsed reply, or None when the turn is skipped."""
        switches = self._reply_switches()
        knowledge, commentary, side_goals = switches["knowledge"], switches["commentary"], switches["side_goals"]
        pathfinder, place_notes, menu_choice = switches["pathfinder"], switches["place_notes"], switches["menu_choice"]
        explore, character, naming = switches["explore"], switches["character"], switches["naming"]
        intent, claim_test, turn_action = switches["intent"], switches["claim_test"], switches["turn_action"]
        schema = (
            reply_schema(knowledge=knowledge, commentary=commentary, side_goals=side_goals, pathfinder=pathfinder,
                         place_notes=place_notes, menu_choice=menu_choice,
                         explore=explore and self._explore_offered,   # the schema names it only when offered
                         character=character, naming=naming, intent=intent, turn_action=turn_action,
                         claim_test=claim_test and self._claim_test_target is not None)
            if self.config.model.json_schema else None
        )
        calls: list[dict[str, Any]] = []
        latency = 0.0
        prompt_tokens: int | None = None
        completion_tokens: int | None = None
        parsed: ParsedReply | None = None
        thinking, why = self._play_thinking(record)

        for attempt in range(2):
            self.notify("model_call", turn=turn, attempt=attempt)
            try:
                response = self._complete_through_outage(turn, attempt, messages, schema, calls, thinking)
            except ModelError as exc:
                self.notify("model_error", turn=turn, attempt=attempt, kind=exc.kind, message=exc.message)
                self.model_errors_in_a_row += 1
                calls.append({"error": exc.as_record()})
                record.invalid_reason = f"model_error:{exc.kind}"
                break
            self.model_errors_in_a_row = 0
            self.result.model_calls += 1
            if attempt == 0 and self.prompt_watch is not None:
                self.prompt_watch.answered(messages, response.prompt_tokens, response.cached_tokens)
            latency += response.latency_s
            prompt_tokens = _add(prompt_tokens, response.prompt_tokens)
            completion_tokens = _add(completion_tokens, response.completion_tokens)
            asked = self.config.model.thinking if thinking is None else thinking
            calls.append(_call_info(response, asked, why))
            record.reply_raw = response.text
            record.thinking = response.thinking or None
            record.truncated = response.truncated
            seen = dict(
                turn=turn,
                attempt=attempt,
                raw=response.text,
                thinking=response.thinking or None,
                latency_s=response.latency_s,
                prompt_tokens=response.prompt_tokens,
                completion_tokens=response.completion_tokens,
                cached_tokens=response.cached_tokens,
                server_timings=response.server_timings,
                first_token_s=response.first_token_s,
                truncated=response.truncated,
                cost_usd=getattr(response, "cost_usd", None),
            )
            ran_long = _thinking_ran_long(response, asked, cap=self._thinking_cap(asked),
                                          reply_cap=self.config.model.max_tokens)
            if ran_long is not None:
                # The hidden thinking ran too long, not the reply: retry with thinking off and say so.
                self.notify("reply", **seen, invalid_reason="thinking_cut")
                self.result.invalid_replies += 1
                record.invalid_reason = "thinking_cut"
                record.extra.setdefault("thinking_cut", []).append(_cut_info(response, ran_long, attempt))
                if attempt == 0:
                    record.attempts.append(_attempt(response, "thinking_cut"))
                    messages = [
                        *messages,
                        {"role": "assistant", "content": response.text or "(empty reply)"},
                        {"role": "user", "content": THINKING_CUT_RETRY},
                    ]
                    thinking, why = "off", "retry_after_cut"
                continue
            try:
                parsed = parse_reply(
                    response.text, truncated=response.truncated, knowledge=knowledge, commentary=commentary,
                    side_goals=side_goals, pathfinder=pathfinder, place_notes=place_notes,
                    rescue=self.config.prompt.reply_rescue, menu_choice=menu_choice, explore=explore,
                    character=character, naming=naming, intent=intent, claim_test=claim_test,
                    turn_action=turn_action,
                )
                if parsed.rescued:
                    record.extra["reply_rescued"] = True  # the object was taken out of prose or a fence around it
                if parsed.no_reasoning:
                    record.extra["no_reasoning"] = True  # played all the same (WP8.62)
                if commentary:
                    parsed = self._tidy_comment(parsed, record)
                record.invalid_reason = None
                self.notify(
                    "reply",
                    **seen,
                    invalid_reason=None,
                    reasoning=parsed.reasoning,
                    actions=describe_presses(parsed.presses),
                    note=parsed.note,
                    comment=None if self._comment_repeated(record) or self._comment_held(record) else parsed.comment,
                    **({"comment_repeat": record.extra["comment"]["same_as_turn"]} if self._comment_repeated(record) else {}),
                )
                break
            except InvalidReply as invalid:
                self.notify("reply", **seen, invalid_reason=invalid.reason)
                self.result.invalid_replies += 1
                record.invalid_reason = invalid.reason
                if attempt == 0:
                    record.attempts.append(
                        Attempt(
                            raw=response.text,
                            invalid_reason=invalid.reason,
                            thinking=response.thinking or None,
                            truncated=response.truncated,
                            latency_s=response.latency_s,
                            prompt_tokens=response.prompt_tokens,
                            completion_tokens=response.completion_tokens,
                        )
                    )
                    retry = retry_message(invalid, knowledge=knowledge, side_goals=side_goals,
                                          pathfinder=pathfinder, menu_choice=menu_choice, naming=naming, turn_action=turn_action,
                                          reply=response.text, thinking=response.thinking)
                    if invalid.reason == "recall_only" and self.knowledge is not None:
                        retry = self._recall_answer(invalid.names, record)   # WP8.56: the entries, then the ask
                    messages = [
                        *messages,
                        {"role": "assistant", "content": response.text or "(empty reply)"},
                        {"role": "user", "content": retry},
                    ]

        record.latency_s = latency if calls else None
        record.prompt_tokens = prompt_tokens
        record.completion_tokens = completion_tokens
        record.extra["model_calls"] = calls
        # The next turn thinks on demand after a turn skipped for an invalid reply (not a server failure).
        reason = record.invalid_reason or ""
        self._skipped_invalid = parsed is None and not reason.startswith("model_error") and reason != "thinking_cut"
        return parsed

    def _recall_answer(self, names: Sequence[str], record: TurnRecord) -> str:
        """The retry message for a reply that only asked to recall entries (``recall_only``, reply rule 11c,
        WP8.56): those entries in full, as the next turn would show them, then the ask for the actions.
        Logged as ``extra["recall_only"]`` (names asked, names found)."""
        found = [entry for name in names if (entry := self.knowledge.get(name)) is not None]
        missing = [name for name in names if self.knowledge.get(name) is None]
        record.extra["recall_only"] = {"names": list(names), "found": [entry.name for entry in found]}
        lines = ["You only asked to recall entries, and sent no action, so nothing has been pressed yet."]
        if found:
            lines.append("Here they are in full:")
            lines += [entry.render() for entry in found]
        lines += [f'You have no entry named "{name}".' for name in missing]
        lines.append('Now send your whole reply again, with the actions to play in "actions" '
                     '(recall is a field of the reply, not an action).')
        return "\n".join(lines)

    def _thinking_cap(self, asked: str | None) -> int:
        """The thinking cap of a call that asked for ``asked`` (``model.thinking_max_tokens``; 0 for a
        call without thinking), as the client applies it."""
        return self.config.model.thinking_max_tokens if asked not in (None, "off") else 0

    def _play_thinking(self, record: TurnRecord) -> tuple[str | None, str]:
        """The thinking level for this turn's play call and why: ``(None, "config")`` (or ``"off"``)
        without ``thinking_on_demand``, when every call asks for ``model.thinking``. With it, thinking
        is on (at ``model.thinking``) when the prompt shows a stuck notice (the nudge, an area notice or
        an escalation, all in ``record.nudge``, shown only under ``loop_detection``) or the last model
        turn was skipped for an invalid reply; else off. Both are things the model is shown this turn."""
        cfg = self.config
        if not cfg.help.thinking_on_demand:
            return None, "config" if cfg.model.thinking != "off" else "off"
        why = []
        if cfg.help.loop_detection and record.nudge:
            why.append("notice")
        if self._skipped_invalid:
            why.append("after_invalid")
        if why:
            return cfg.model.thinking, "+".join(why)
        return "off", "not_needed"

    def _reflection_thinking(self, trigger: str) -> tuple[str | None, str]:
        """Like ``_play_thinking`` for a reflection: with ``thinking_on_demand``, on as
        ``model.thinking_reflections`` says (``all``, ``escalation_milestone`` or ``none``)."""
        cfg = self.config
        if not cfg.help.thinking_on_demand:
            return None, "config" if cfg.model.thinking != "off" else "off"
        which = cfg.model.thinking_reflections
        if which == "all" or (which == "escalation_milestone" and {"escalation", "milestone"} & set(trigger.split("+"))):
            return cfg.model.thinking, "reflection"
        return "off", "not_needed"

    # ----------------------------------------------------------- commentary

    def _tidy_comment(self, parsed: ParsedReply, record: TurnRecord) -> ParsedReply:
        """Cut a long comment, log what became of the comment and tell the model about a
        cut or a dropped one on its next turn. Returns the reply with the comment as kept."""
        original = parsed.comment
        notices: list[str] = []
        info: dict[str, Any] = {}
        if parsed.comment_problem:
            info = {"text": None, "problem": parsed.comment_problem}
            notices.append(parsed.comment_problem[0].upper() + parsed.comment_problem[1:] + ".")
        elif original:
            cap = (self.config.character.comment_tokens if getattr(self.config.help, "character", False)
                   else self.config.prompt.comment_tokens)
            kept, was_cut = cut_text(original, cap)
            info = {"text": kept, "cut": was_cut}
            if was_cut:
                info["original"] = original
                notices.append("Your comment was too long and was cut short. Keep a comment to one or two sentences.")
                parsed = replace(parsed, comment=kept)
        # The same words as the previous turn's comment: kept in the log (flagged), but the history shows a
        # pointer in its place and the watch window is not sent it as new. Never a reason to lose the presses.
        shown_text = info.get("text") if info else None
        if isinstance(shown_text, str) and shown_text:
            last = self._last_comment
            if last is not None and last[0] == record.turn - 1 and same_words(shown_text, last[1]):
                info["repeated"] = True
                info["same_as_turn"] = last[0]
            self._last_comment = (record.turn, shown_text)
        else:
            self._last_comment = None
        if info:
            record.extra["comment"] = info
        else:
            record.extra.pop("comment", None)
        if getattr(self.config.help, "character", False):   # WP8.21; the comment is optional since WP8.22
            record.extra.pop("comment_missing", None)
            record.extra.pop("comment_invite", None)
            record.extra.pop("moment_missed", None)
            if isinstance(shown_text, str) and shown_text:
                self._quiet_turns = 0
                held = self._comment_held_by_gap(parsed, record)
                if held is not None:   # WP8.23: logged, but neither watched, remembered nor checked
                    info["held"] = held
                    self._last_comment = None   # the same words next turn would be new to the watchers
                else:
                    self._last_shown_comment = record.turn
                    reworded = next((t for t, text in reversed(self._recent_comments)
                                     if t < record.turn and is_rewording(shown_text, text)), None)
                    if reworded is not None:
                        info["reworded"] = reworded
                        notices.append(COMMENT_REWORDED.format(turn=reworded))
                    opener = opening_word(shown_text)
                    if (reworded is None and self._recent_comments and opener and opener not in OPENER_ARTICLES
                            and opener == opening_word(self._recent_comments[-1][1])):
                        info["same_opener"] = opener
                        notices.append(SAME_OPENER.format(word=opener))
                    self._recent_comments.append((record.turn, shown_text))
            elif not parsed.comment_problem:
                record.extra["comment_missing"] = True
                level = _monologue.level_of(self.config) or _monologue.DEFAULT
                if self._moment_asked:
                    record.extra["moment_missed"] = self._moment_asked
                    if _monologue.tells_missed(level):   # under "always" only logged: nearly every turn asks
                        notices.append(MOMENT_MISSED.format(moment=self._moment_asked))
                self._quiet_turns += 1
                quiet = self.config.character.quiet_turns if _monologue.invites(level) else 0
                if quiet and self._quiet_turns >= quiet:
                    record.extra["comment_invite"] = self._quiet_turns
                    notices.append(COMMENT_INVITE.format(n=self._quiet_turns))
                    self._quiet_turns = 0
            if parsed.character_problem:
                record.extra["character_problem"] = parsed.character_problem
                notices.append(parsed.character_problem[0].upper() + parsed.character_problem[1:] + ".")
        self.knowledge_notice = _join_notices(self.knowledge_notice, notices)
        return parsed

    def _monologue_ask(self, status: StuckStatus, observation: Observation, place_changed: bool) -> None:
        """Under a monologue level (``[character] monologue`` ``low``, ``high`` or ``always``; ``harness.core.monologue``):
        the last act's moments, with what this observation shows of it (a change of place, an episode going on, the
        stuck detector's novelty), decide whether this prompt asks for a comment; if so the ask joins the notices
        (``MOMENT_ASK``) and ``_pending_moment`` holds its words, as an adapter's ``moment`` does under ``moments``."""
        pending, self._pending_act = self._pending_act, None
        level = _monologue.level_of(self.config)
        if pending is None or level is None or level == _monologue.DEFAULT:
            return
        moments, seen_text, episode_before = pending
        words = _monologue.ask_words(level, moments, seen_text=seen_text, place_changed=place_changed,
                                     episode=episode_before or observation.episode is not None, novel=bool(status.novel))
        if words:
            self._pending_moment = words
            self.knowledge_notice = _join_notices(self.knowledge_notice, [MOMENT_ASK.format(moment=words)])

    @staticmethod
    def _comment_repeated(record: TurnRecord) -> bool:
        info = record.extra.get("comment")
        return isinstance(info, dict) and bool(info.get("repeated"))

    @staticmethod
    def _comment_held(record: TurnRecord) -> bool:
        """The turn's comment was held back by ``[character] min_gap`` (WP8.23)."""
        info = record.extra.get("comment")
        return isinstance(info, dict) and info.get("held") is not None

    def _comment_held_by_gap(self, parsed: ParsedReply, record: TurnRecord) -> int | None:
        """``help.character`` with ``[character] min_gap`` (WP8.23): the turn of the last comment shown when this
        turn's comment comes fewer than ``min_gap`` turns after it, on a turn that is no moment; else None (shown).
        A moment here is what the loop can see of the moments the comment field lists: the prompt asked for a
        comment (``MOMENT_ASK``) or showed a stuck notice (under ``loop_detection``), the last action took the
        player to another place, or the reply changes the goals (``goals`` or ``done``)."""
        gap = _monologue.gap(_monologue.level_of(self.config) or _monologue.DEFAULT, self.config.character.min_gap)
        last = self._last_shown_comment
        if not gap or last is None or record.turn - last >= gap:
            return None
        if self._moment_asked or (record.nudge and self.config.help.loop_detection):
            return None
        if record.extra.get("place_changed") or parsed.goals is not None or parsed.done:
            return None
        return last

    # ------------------------------------------------------- knowledge base

    def _set_aside_payload(self) -> dict[str, Any]:
        """``{"set_aside": [{"text", "turn"}, ...]}`` for the observer's payloads, only when the list is not empty."""
        if self.knowledge is None or not self.knowledge.set_aside:
            return {}
        return {"set_aside": [a.to_json() for a in self.knowledge.set_aside]}

    def _pinned_payload(self) -> dict[str, Any]:
        """``{"pinned": [...]}`` for the observer's payloads, only when the operator has pinned goals."""
        if self.knowledge is None or not self.knowledge.pinned:
            return {}
        return {"pinned": list(self.knowledge.pinned)}

    def _side_goals_payload(self) -> dict[str, Any]:
        """``{"side_goals": [...]}`` for the observer's payloads, only with the ``side_goals`` switch on."""
        if self.knowledge is None or not self.config.help.side_goals:
            return {}
        return {"side_goals": list(self.knowledge.side_goals)}

    def _escalation(self, status: StuckStatus, turn: int) -> tuple[Escalation | None, bool, NextPlan | None, bool]:
        """The detector's escalation on this turn, if any; whether the goals are the same as at the
        previous escalation of the series (compared as lists; never true for the first of a series or
        without a knowledge base; logged only); and, from the second escalation of a series on, with a
        knowledge base, the ``next`` the model wrote since the previous one (its turn at or after that
        escalation's) or, when it wrote none, ``plan_missing``. The goals and the turn are remembered
        here for the next one; the loop never changes a goal."""
        escalation = status.escalation
        if escalation is None:
            return None, False, None, False
        goals = tuple(self.knowledge.goals) if self.knowledge is not None else None
        kept = (
            escalation.number > 1 and goals is not None and bool(goals)
            and self._escalation_goals is not None and goals == self._escalation_goals
        )
        plan, missing = None, False
        if escalation.number > 1 and self.knowledge is not None and self._escalation_turn is not None:
            latest = self.knowledge.next_plan
            if latest is not None and latest.turn >= self._escalation_turn:
                plan = latest
            else:
                missing = True
        self._escalation_goals = goals
        self._escalation_turn = turn
        return escalation, kept, plan, missing

    def _place_of(self, text: str) -> str | None:
        """The adapter's optional ``place_of`` (see ``Adapter``): the location label a goal's text points
        at, or None. A missing method or any failure is None; it must read only, never step the game."""
        place_of = getattr(self.adapter, "place_of", None)
        if place_of is None:
            return None
        try:
            where = place_of(text)
        except Exception:
            return None
        return where if isinstance(where, str) and where.strip() else None

    def _goal_notes(self) -> dict[str, str]:
        """What the adapter's optional ``spot_of`` (see ``Adapter``) says is, right now, at the
        coordinates each goal and side goal names: goal text to one sentence, only for goals it has
        something to say about. It is given the place the goal's tag names (``GoalStamp.about``, the
        adapter's own ``place_of`` when the goal was written) so that it can speak of that place
        first, and the location label of the turn the goal was written in (``GoalStamp.place``,
        ``written``; WP8.19: a side goal written in Oak's lab about "(13,17)" was told as "Here in
        Viridian City, (13,17) is off screen now." and rewritten as a Viridian goal). Both are opaque
        labels to the core. An adapter whose ``spot_of`` takes no ``written`` (or no ``about``) is asked
        without it. Asked on every prompt whatever the switches say (``build_prompt`` shows it only under
        ``goal_check``). A missing method or any failure gives nothing; it must read
        only, never step the game."""
        if getattr(self.adapter, "spot_of", None) is None or self.knowledge is None:
            return {}
        stamps = [(g, self.knowledge.goal_stamp(g)) for g in self.knowledge.goals]
        stamps += [(g, self.knowledge.side_goal_stamp(g)) for g in self.knowledge.side_goals]
        return self._spot_notes([(g, None if s is None else s.about, None if s is None else s.place)
                                 for g, s in stamps])

    def _place_spots(self, place: str | None) -> dict[str, str]:
        """``_goal_notes`` for the notes on the place the player is in (``place_notes``, WP8.59), each written
        there: on Dec 13, 2026 "The lab exit door at (16,13) leads back to Pallet Town", written on Route 1 and
        shown on 35 prompts, sent Ornith 9B 38 steps to a tile of open ground."""
        if getattr(self.adapter, "spot_of", None) is None or self.knowledge is None or not self.config.help.place_notes:
            return {}
        return self._spot_notes([(n.text, None, place) for n in self.knowledge.place_notes(place)])

    def _entries_note(self, entries: list[tuple[str, str | None]]) -> str | None:
        """The adapter's optional ``entries_note`` for the memory entries a prompt shows (WP7.80); None when it has
        none, has nothing to say or fails."""
        ask = getattr(self.adapter, "entries_note", None)
        try:
            note = ask(entries) if ask is not None else None
        except Exception:
            return None
        return note if isinstance(note, str) and note.strip() else None

    def _spot_notes(self, asked: Sequence[tuple[str, str | None, str | None]]) -> dict[str, str]:
        """``spot_of`` for each ``(text, about, written)``: the text to its sentence."""
        spot_of = self.adapter.spot_of
        notes: dict[str, str] = {}
        # ``reach``: the note may carry the planner's marks of the way ("no way found from here"), which
        # are help of the pathfinder as the explored text's are (WP8.20), so only with that switch on.
        reach = self.config.help.pathfinder
        for goal, about, written in asked:   # the place its coordinates are in; where the player was writing it
            # an adapter whose spot_of takes no ``reach``, no ``written`` (or only the text) is asked with less
            asks = [{"about": about, "written": written}, {"about": about}, {}]
            if reach:
                asks.insert(0, {"about": about, "written": written, "reach": True})
            note = None
            try:
                for i, kwargs in enumerate(asks):
                    try:
                        note = spot_of(goal, **kwargs)
                        break
                    except TypeError:
                        if i == len(asks) - 1:
                            raise
            except Exception:
                continue
            if isinstance(note, str) and note.strip():
                notes[goal] = " ".join(note.split())
        return notes

    def _matchup(self, observation: Observation, battle_record: dict[str, Any] | None,
                 catch_facts: dict[str, Any] | None = None) -> tuple[dict[str, Any] | None, bool]:
        """The adapter's optional ``matchup_line`` (WP8.52) for this prompt and whether ``build_prompt`` will show
        its line: ``({"line", "anchor", "after", ...}, shown)``, ``after`` being the ``battle_record`` lines the
        prompt shows after the anchor. Asked on every prompt whatever the switches say (the adapter answers at the
        battle's action menu and move list only); the channels it may count types from are the ones this config
        shows (``dialog_text``, ``screenshot``). A missing method, a malformed answer or any failure gives None; it
        must read only."""
        method = getattr(self.adapter, "matchup_line", None)
        if method is None:
            return None, False
        help_ = self.config.help
        channels = [c for c, on in (("dialog", help_.dialog_text), ("screenshot", help_.screenshot)) if on]
        try:
            out = method(channels)
        except Exception:  # noqa: BLE001 - a broken record must never cost a turn
            return None, False
        if not isinstance(out, dict):
            return None, False
        record_shown = bool(battle_record and getattr(help_, "battle_record", False) and help_.ram_facts
                            and help_.knowledge_base)
        after = list(battle_record["lines"]) if record_shown else []
        if shown_catch_facts(self.config, catch_facts) is not None:   # WP8.53's lines come after the record's
            after += list(catch_facts["lines"])
        out = {**out, "after": after}
        shown = bool(getattr(help_, "matchup_record", False) and help_.ram_facts and help_.dialog_text
                     and with_matchup(shown_facts(help_, observation, battle_record.get("facts_text")
                                                  if battle_record else None, catch_facts), out) is not None)
        return out, shown

    def _game_knowledge(self, foe_line: bool = True) -> str | None:
        """What the adapter's optional ``game_knowledge`` (WP8.33) says the player has learned in this game,
        ranked by the words of the goals and side goals (and pinned goals), at most
        ``prompt.game_knowledge_tokens`` long. Asked on every prompt whatever the switches say
        (``build_prompt`` shows it only under ``game_knowledge``). A missing method, an empty text or any
        failure gives None; it must read only, never step the game."""
        method = getattr(self.adapter, "game_knowledge", None)
        if method is None:
            return None
        words: list[str] = []
        if self.knowledge is not None:
            words = list(self.knowledge.pinned) + list(self.knowledge.goals) + list(self.knowledge.side_goals)
        try:
            if foe_line:
                text = method(words, self.config.prompt.game_knowledge_tokens)
            else:   # WP8.52: the matchup line rendered, so the ledger leaves out its line on the foe now
                text = method(words, self.config.prompt.game_knowledge_tokens, foe_line=False)
        except Exception:  # noqa: BLE001 - a broken section must never cost a turn
            return None
        return text if isinstance(text, str) and text.strip() else None

    # --- WP8.53 to WP8.55 ---

    def _goal_words(self) -> list[str]:
        """The pinned goals, goals and side goals the model can see (side goals only under ``side_goals``)."""
        if self.knowledge is None:
            return []
        side = list(self.knowledge.side_goals) if self.config.help.side_goals else []
        return list(self.knowledge.pinned) + list(self.knowledge.goals) + side

    def _ask_adapter(self, name: str, *args: Any, turn: int) -> Any:
        """The adapter's optional read-only method ``name`` with ``turn`` (or without it, for an adapter whose
        method takes none); None when it is missing or fails."""
        method = getattr(self.adapter, name, None)
        if method is None:
            return None
        try:
            try:
                return method(*args, turn=turn)
            except TypeError:
                return method(*args)
        except Exception:  # noqa: BLE001 - a broken record must never cost a turn
            return None

    def _catch_facts(self, turn: int) -> dict[str, Any] | None:
        """The adapter's optional ``catch_facts`` (WP8.53): ``{"lines", "cases", ..., "facts_text",
        "facts_text_record"}`` in a wild battle under a catch goal, else None. Asked every turn after
        ``battle_record``; ``build_prompt`` shows it only under ``catch_facts``."""
        out = self._ask_adapter("catch_facts", self._goal_words(), turn=turn)
        if not isinstance(out, dict) or not out.get("lines") or not isinstance(out.get("facts_text"), str):
            return None
        return out

    def _remedy_record(self, turn: int) -> dict[str, Any] | None:
        """The adapter's optional ``remedy_record`` (WP8.55): what a heal trigger decided, with ``line`` (None
        while it waits or has nothing to say), else None. Asked every turn; shown only under ``remedy_record``."""
        out = self._ask_adapter("remedy_record", self._goal_words(), turn=turn)
        return out if isinstance(out, dict) else None

    def _move_record(self, turn: int) -> dict[str, Any] | None:
        """The adapter's optional ``move_record`` (WP7.91): ``{"lines", ...}`` on a screen where a move is learned or
        forgotten, else None. Asked every turn (it also tells the adapter the turn its next act belongs to); shown
        only under ``move_record``."""
        p = self.config.prompt
        out = self._ask_adapter("move_record", getattr(p, "move_record_scope", "game"),
                                getattr(p, "move_record_battles", 4), turn=turn)
        return out if isinstance(out, dict) and out.get("lines") else None
    def _obstacle_record(self, turn: int) -> dict[str, Any] | None:
        """The adapter's optional ``obstacle_record`` for the last observation (WP7.90), else None."""
        out = self._ask_adapter("obstacle_record", turn=turn)
        return out if isinstance(out, dict) and out.get("text") else None

    def _progress_record(self, turn: int) -> dict[str, Any] | None:
        """The adapter's optional ``progress_record`` for the last observation (WP8.60), else None."""
        out = self._ask_adapter("progress_record", turn=turn)
        return out if isinstance(out, dict) else None

    def _said_before_prompt(self, turn: int) -> dict[str, Any] | None:
        """What the said-against-pressed keeper decided for this prompt (WP8.54), from the adapter's optional
        ``menu_now``; None when nothing waits."""
        if not self.said_pressed.waiting:
            return None
        menu = None
        method = getattr(self.adapter, "menu_now", None)
        if method is not None:
            try:
                menu = method()
            except Exception:  # noqa: BLE001
                menu = None
        return self.said_pressed.before_prompt(turn, menu if isinstance(menu, dict) else None)

    def _said_after_act(self, turn: int, reasoning: str | None, record: TurnRecord) -> None:
        """Compare the reply's reasoning with the act's menu picks (the adapter's optional ``menu_picks``) and
        log it (WP8.54); whatever the switch says."""
        method = getattr(self.adapter, "menu_picks", None)
        if method is None:
            return
        try:
            picks = method()
        except Exception:  # noqa: BLE001
            return
        decided = self.said_pressed.after_act(turn, reasoning, picks if isinstance(picks, list) else None)
        if decided is not None:
            record.extra.setdefault("said_vs_pressed", {})["act"] = decided

    # --- end WP8.53 to WP8.55 ---

    def _battle_record(self, turn: int | None = None) -> dict[str, Any] | None:
        """The adapter's optional ``battle_record`` (WP8.45) for this prompt: ``{"lines", "goal", "facts_text"}``
        while the player is in a wild battle under a goal about catching, asked with the pinned goals, goals and
        side goals on every prompt whatever the switches say (the adapter also uses the goals to mark whether a
        battle began while catching; ``build_prompt`` shows the facts with the lines only under
        ``battle_record``). A missing method, a malformed answer or any failure gives None; it must read only."""
        method = getattr(self.adapter, "battle_record", None)
        if method is None:
            return None
        words: list[str] = []
        if self.knowledge is not None:
            # Only goals the model can see under the switches (WP8.48): side goals kept in a memory but not shown
            # (side_goals off, e.g. a save made under another config) must not switch the tally on.
            side = list(self.knowledge.side_goals) if self.config.help.side_goals else []
            words = list(self.knowledge.pinned) + list(self.knowledge.goals) + side
        try:
            try:   # with the turn, so "N turns ago" counts turns, not acts (WP8.53's fix)
                out = method(words, turn=turn) if turn is not None else method(words)
            except TypeError:
                out = method(words)
        except Exception:  # noqa: BLE001 - a broken record must never cost a turn
            return None
        if not isinstance(out, dict) or not out.get("lines") or not isinstance(out.get("facts_text"), str):
            return None
        return out

    def _goal_tie(self) -> dict[str, Any] | None:
        """The adapter's optional ``goal_tie`` (WP8.46) for the first goal of this prompt: the first pinned goal
        when there is one, else the model's goal 1, with the place its tag names (``GoalStamp.about``). Returns
        ``{"kind", "line", "target", "goal", "source"}`` with the words for whose goal it is in front of the
        adapter's line (``GOAL_TIE_OWN`` / ``GOAL_TIE_PINNED``), or None. Asked on every prompt whatever the
        switches say (``build_prompt`` shows the line only under ``goal_tie``). A missing method, a malformed
        answer or any failure gives None; it must read only."""
        method = getattr(self.adapter, "goal_tie", None)
        if method is None or self.knowledge is None:
            return None
        if self.knowledge.pinned:
            goal, source, about = self.knowledge.pinned[0], "pinned", None
        elif self.knowledge.goals:
            goal, source = self.knowledge.goals[0], "own"
            stamp = self.knowledge.goal_stamp(goal)
            about = stamp.about if stamp is not None else None
        else:
            return None
        # Without the pathfinder a go_to item is not parsed, so the adapter is told not to name one (WP8.48); with it
        # the call is as before, so an adapter without the keyword is asked exactly as it was.
        go_to = bool(getattr(self.config.help, "pathfinder", False))
        calls = [lambda: method(goal, about), lambda: method(goal)]
        if not go_to:
            calls.insert(0, lambda: method(goal, about, go_to=False))
        try:
            out = None
            for i, call in enumerate(calls):
                try:
                    out = call()
                    break
                except TypeError:
                    if i == len(calls) - 1:
                        raise
        except Exception:  # noqa: BLE001 - a broken tie must never cost a turn
            return None
        if not isinstance(out, dict) or not isinstance(out.get("line"), str) or not out["line"].strip():
            return None
        prefix = GOAL_TIE_PINNED if source == "pinned" else GOAL_TIE_OWN
        return {"kind": out.get("kind"), "line": f"{prefix} {' '.join(out['line'].split())}",
                "target": out.get("target"), "goal": goal, "source": source}

    def _stale_goals(self, turn: int) -> list[str]:
        """The goals and side goals written ``prompt.goal_stale_turns`` turns ago or more (none when that is 0)."""
        limit = self.config.prompt.goal_stale_turns
        if self.knowledge is None or limit <= 0:
            return []
        kb = self.knowledge
        stamped = [(g, kb.goal_stamp(g)) for g in kb.goals] + [(g, kb.side_goal_stamp(g)) for g in kb.side_goals]
        return [g for g, stamp in stamped if stamp is not None and turn - stamp.turn >= limit]

    def _step_before_prompt(self, turn: int, observation: Observation,
                            hints_shown: list[dict[str, Any]]) -> tuple[dict[str, Any] | None, str | None]:
        """``help.intent`` (WP8.37): before this turn's prompt, follow the step's goal through what changed the
        goals since the last turn (a reflection, the operator, the ladder, the goal menu), note what took the
        screen against the last turn (the adapter's episode, the dialog, the hints shown in this prompt), and
        build the step's line. Notices (a step whose goal is gone) join this turn's knowledge notice. Returns
        ``(extra["step"], the section's body)``; ``(None, None)`` without the switch."""
        if self.steps is None:
            return None, None
        changes, notices = self.steps.reconcile(turn)
        self._step_saved = self.steps.snapshot()   # put back if the server never answers this prompt (WP8.58)
        changes += self.steps.observe(turn, episode=observation.episode, dialog=observation.dialog_text,
                                      hints=[f"{h['turn']}:{h['text']}" for h in hints_shown],
                                      free=getattr(observation, "free", None))
        text = self.steps.prompt_text(turn)
        info = self.steps.log(turn, text)
        info["changes"] = changes
        if notices:
            self.knowledge_notice = _join_notices(self.knowledge_notice, notices)
        if changes:
            self.notify("step", turn=turn, changes=changes, step=info["active"])
        return info, text

    def _apply_step(self, sent: Any, problem: str | None, turn: int, place: str | None,
                    by: str = "reply", shown_goals: list[str] | None = None) -> tuple[list[dict[str, Any]], list[str]]:
        """``help.intent``: apply what a reply or a reflection sent in ``step``; ``(changes, notices)``.
        ``shown_goals``: the goals as its prompt numbered them, before its own writes (WP8.58)."""
        if self.steps is None:
            return [], []
        changes, notices = self.steps.apply(sent, turn, place, by=by, shown_goals=shown_goals)
        if problem:
            notices = [problem[0].upper() + problem[1:] + ".", *notices]
            changes = [{"kind": "problem", "turn": turn, "problem": problem}, *changes]
        if changes:
            self.notify("step", turn=turn, changes=changes,
                        step=None if self.steps.step is None else self.steps.step.to_json())
        return changes, notices

    def _entries_shown(self, prompt: Any, turn: int, recalled: Sequence[str] = ()) -> list[Any]:
        """``KnowledgeBase.note_shown`` for a prompt just built; the changes it made (none under "refuse")."""
        if self.knowledge is None:
            return []
        moved = self.knowledge.note_shown(prompt.entries_shown, turn, recalled)
        if moved:
            self.notify("knowledge", turn=turn, changes=[c.line() for c in moved])
        return moved

    def _apply_knowledge(self, turn: int, parsed: ParsedReply, record: TurnRecord, observation: Observation) -> None:
        """Apply a valid reply's goals, done, remember, place note and recall; log and announce them."""
        assert self.knowledge is not None
        parsed, examples, example_notice = without_examples(parsed)   # WP8.59
        shown = shown_every_turn(self.config.help, observation, (self._matchup_line,) if self._matchup_line else ())
        seen = self._game_text(self.seen_text, observation.dialog_text) if self.config.help.goal_ladder else None
        goals_shown = list(self.knowledge.goals)   # as the prompt numbered them, for the step (WP8.58)
        changes = self.knowledge.apply(parsed.goals, parsed.remember, turn, side_goals=parsed.side_goals, shown=shown,
                                       place=observation.location, done=parsed.done, about=self._place_of,
                                       next_text=parsed.next, next_start=turn, seen=seen)
        if self.config.help.place_notes:
            changes += self.knowledge.apply_place(observation.location, parsed.place_note, turn, shown=shown)
        known: list[str] = []
        notices = [c.notice for c in changes if c.notice]
        if example_notice:
            notices.append(example_notice)
        if parsed.side_goals_problem:
            notices.append(parsed.side_goals_problem[0].upper() + parsed.side_goals_problem[1:] + ".")
        if parsed.place_note_problem:
            notices.append(parsed.place_note_problem[0].upper() + parsed.place_note_problem[1:] + ".")
        if parsed.done_problem:
            notices.append(parsed.done_problem[0].upper() + parsed.done_problem[1:] + ".")
        if parsed.next_problem:
            notices.append(parsed.next_problem[0].upper() + parsed.next_problem[1:] + ".")
        if self.steps is not None:   # help.intent: after the goals, so a step for a goal just taken off ends
            step_changes, step_notices = self._apply_step(parsed.step, parsed.step_problem, turn, observation.location,
                                                          shown_goals=goals_shown)
            notices += step_notices
            info = record.extra.setdefault("step", self.steps.log(turn))
            info["changes"] = list(info.get("changes") or []) + step_changes
            info["after"] = None if self.steps.step is None else self.steps.step.to_json()
        for name in parsed.recall:
            entry = self.knowledge.get(name)
            if entry is None:
                notices.append(f'You have no entry named "{name}" to recall.')
            else:
                known.append(entry.name)
        self.recall = tuple(known)
        self.knowledge_notice = _join_notices(self.knowledge_notice, notices)
        before = record.extra.get("knowledge")  # the operator's changes come first: they were made first
        earlier = list(before.get("changes") or []) if isinstance(before, dict) else []
        record.extra["knowledge"] = {
            "changes": earlier + [c.to_json() for c in changes],
            "recall": list(parsed.recall),
            "notice": self.knowledge_notice,
        }
        if examples:
            record.extra["knowledge"]["examples_dropped"] = examples
        if parsed.side_goals_problem:
            record.extra["knowledge"]["side_goals_problem"] = parsed.side_goals_problem
        if parsed.place_note_problem:
            record.extra["knowledge"]["place_note_problem"] = parsed.place_note_problem
        if parsed.done_problem:
            record.extra["knowledge"]["done_problem"] = parsed.done_problem
        if parsed.writes_cut:
            record.extra["knowledge"]["writes_cut"] = list(parsed.writes_cut)
        if parsed.next_problem:
            record.extra["knowledge"]["next_problem"] = parsed.next_problem
        if changes:
            self.notify(
                "knowledge", turn=turn, changes=[c.line() for c in changes],
                **({"goals": list(self.knowledge.goals), **self._side_goals_payload()} if self.config.help.side_goals else {}),
            )

    # ----------------------------------------------------------- reflection

    def _remember_turn(self, record: TurnRecord, dialog: str | None) -> None:
        """Keep what happened this turn for the next reflection."""
        self.transcript.append(
            TranscriptTurn(
                turn=record.turn,
                requested=tuple(record.actions),
                executed=tuple(record.executed),
                stop_event=record.stop_event,
                feedback=record.feedback,
                seen_text=tuple(record.extra.get("seen_text", ())),
                dialog=dialog,
                skipped=record.skipped,
                skip_reason=((skip_reason(record.invalid_reason, record.reply_raw, self._reply_switches(),
                                          record.thinking) or "no reply")
                             if record.skipped else None),
            )
        )
        del self.transcript[:-_TRANSCRIPT_KEEP]
        stuck = record.extra.get("stuck")
        if isinstance(stuck, dict):
            self._stretch["turns_new"] += bool(stuck.get("novel"))
            self._stretch["turns_counted"] += bool(stuck.get("area_counted"))
        self._stretch["milestones"] += len(record.milestones_new)
        if self.config.help.goal_menu:  # what the stall sentence counts (harness.core.goal_menu.stall_sentence)
            notes = record.extra.get("goal_notes")
            self._menu_log.append({"turn": record.turn, "notes": dict(notes) if isinstance(notes, dict) else {},
                                   "novel": logged_novelty(stuck),    # a battle turn is not "nothing new" (WP8.58)
                                   **game_texts(record.extra.get("dialog_text"), record.extra.get("seen_text"),
                                                record.extra.get("opposing"), record.extra.get("team"),
                                                record.actions)})   # WP7.89
        if record.milestones_new and self.knowledge is not None and self.knowledge.forced_off:
            # a milestone is progress: goals set aside at the review limit may be taken up again
            record.extra["review_forced_cleared"] = self.knowledge.clear_forced()

    def _review_context(self, record: TurnRecord) -> GoalReviewContext:
        """The goal review's view of the stretch since the last review: progress is a milestone, or new
        things met on at least ``prompt.goal_review_new_share`` of the turns with a novelty set; when
        something new was last met is the stuck detector's count, given while it has met anything."""
        s = self._stretch
        share = self.config.prompt.goal_review_new_share
        progressed = s["milestones"] > 0 or (s["turns_counted"] > 0 and s["turns_new"] >= share * s["turns_counted"])
        stuck = record.extra.get("stuck")
        since = stuck.get("turns_since_novelty") if isinstance(stuck, dict) else None
        if not isinstance(since, int) or not self.detector.summary().get("novelty_tokens"):
            since = None
        return GoalReviewContext(self.config.prompt.goal_review_keeps, progressed, since,
                                 limit_mode=self.config.prompt.goal_review_limit,
                                 min_turns=self.config.prompt.goal_review_turns, now=record.turn)

    def _maybe_hold_for_reflection(
        self, record: TurnRecord, screenshot: Any, label: str | None, area: int = 0, untried: str | None = None,
        escalation: Escalation | None = None, plan: NextPlan | None = None, plan_missing: bool = False,
    ) -> None:
        """``area`` is the length of the window of an area notice that fired on this turn (0:
        none, or ``loop_detection`` is off, which hides the notice and so its reflection too).
        ``escalation`` (None unless ``loop_detection`` is on) makes it the escalation's reflection,
        which takes the place of the area notice's: one call, trigger ``escalation``."""
        if escalation is not None:
            area = 0
        since = record.turn - self.last_reflection_turn
        milestone = bool(record.milestones_new)
        interval = since >= self.config.prompt.reflection_interval
        triggers = [
            name for name, on in (("event", bool(label)), ("milestone", milestone), ("interval", interval),
                                  ("area", bool(area)), ("escalation", escalation is not None))
            if on
        ]
        if not triggers:
            return
        reason = ReflectionReason(
            event=label,
            milestone=milestone,
            interval=interval,
            turns=since,
            first=self.result.reflections + self.result.reflection_failures == 0,
            area=area,
            untried=untried if area or escalation is not None else None,
            escalation=escalation,
            plan=plan if escalation is not None else None,
            plan_missing=plan_missing and escalation is not None,
        )
        self.pending = _Pending(record, screenshot, reason, "+".join(triggers))

    def _finish_pending(self, observation) -> None:
        """Run the held-back reflection against ``observation``, then write the
        record of the turn it follows."""
        pending = self.pending
        assert pending is not None
        if self._loaded_this_turn:
            pending.record.extra["reflection"] = {
                "trigger": pending.trigger,
                "skipped": "a checkpoint was loaded before it could run",
            }
        else:
            if self.config.help.goal_ladder:
                rest = self._ladder(pending, observation)
            elif self.config.help.goal_menu:
                rest = self._goal_menu(pending, observation)
            else:
                rest = pending
            if rest is not None:
                self._reflect(rest, observation)
        self.pending = None
        self._log(pending.record, pending.screenshot)

    # ----------------------------------------------------------- goal ladder

    def _game_text(self, seen: Sequence[str], dialog: str | None) -> str | None:
        """The game's text a prompt showed (the text that went by in the last act, then the text on screen),
        flattened and cut to ``prompt.history_text_tokens``, for a goal's stamp (``GoalStamp.seen``); "" when
        none was shown (recorded as none, unlike None: not recorded)."""
        boxes = [" ".join(t.split()) for t in (*seen, dialog or "") if t and t.strip()]
        boxes = list(dict.fromkeys(boxes))
        if not boxes:
            return ""
        return cut_text(" / ".join(boxes), self.config.prompt.history_text_tokens)[0]

    def _progress_mark(self, observation: Observation) -> str:
        """The ladder's progress mark: the adapter's ``story_mark``, else the milestones reached so far."""
        mark = getattr(observation, "story_mark", None)
        if isinstance(mark, str) and mark:
            return mark
        return "milestones:" + ",".join(sorted(self.prior_milestones | set(self.result.milestones)))

    def _wake_waiting(self, turn: int, observation: Observation) -> dict[str, Any] | None:
        """Under ``goal_ladder``, at the start of a turn: when the progress mark differs from the last turn's,
        the goals forced off by the ladder may be taken up again, and every goal waiting under another mark
        comes back to the goals; the model is told this turn. Returns what to log, or None."""
        mark = self._progress_mark(observation)
        before, self._ladder_mark = self._ladder_mark, mark
        if self.knowledge is None:
            return None
        info: dict[str, Any] = {}
        if before is not None and before != mark and any(f.why == "ladder" for f in self.knowledge.forced_off):
            info["forced_cleared"] = self.knowledge.clear_forced()
        changes, woken = self.knowledge.wake_waiting(mark, turn, holds=self._block_holds)
        if woken:
            info.update(mark_was=[w.mark for w in woken], mark_now=mark, goals=[w.text for w in woken],
                        changes=[c.to_json() for c in changes])
            names = "; ".join(f'"{w.text}"' for w in woken)
            back = "is" if len(woken) == 1 else "are"
            self.knowledge_notice = _join_notices(self.knowledge_notice, [
                f"{names} {back} back on your goals: something in the game has changed since "
                f"{'it was' if len(woken) == 1 else 'they were'} set to wait."])
            self.notify("knowledge", turn=turn, changes=[c.line() for c in changes])
        return info or None

    def _block_holds(self, waiting: Any) -> bool:
        """Whether the record still holds the block a waiting goal waits for: the adapter's evidence for
        the goal (``goal_evidence``) lists the same line, numbers aside (its counts and "N turns ago" move).
        False when the adapter gives no evidence."""
        evidence_fn = getattr(self.adapter, "goal_evidence", None)
        if evidence_fn is None or not waiting.block:
            return False
        about = waiting.stamp.about if waiting.stamp is not None else None
        found = evidence_fn(waiting.text, about, None) or {}
        mask = lambda text: re.sub(r"\d+", "#", " ".join(str(text).split()))
        return mask(waiting.block) in {mask(b) for b in found.get("blocks") or ()}

    def _ladder(self, pending: _Pending, observation: Observation) -> _Pending | None:
        """Under ``goal_ladder``: run the ladder in place of a reflection an area notice or an escalation started
        (module docstring, "Goal ladder"). Returns the pending reflection still to run: the whole one when the
        ladder did not run, one for the other triggers when it did, or None."""
        triggers = pending.trigger.split("+")
        ours = [t for t in triggers if t in ("area", "escalation")]
        if not ours or self.knowledge is None:
            return pending
        record = pending.record
        turn = record.turn
        candidates = ladder_candidates(self.config, self.knowledge, turn)
        if not candidates:
            record.extra["ladder"] = {"trigger": "+".join(ours), "skipped": "no goal qualifies"}
            return pending
        escalation = pending.reason.escalation
        if escalation is not None:
            repeats, repeats_turns = list(escalation.actions), escalation.turns
        else:
            repeats_turns = self.config.stuck.area_turns
            repeats = repeated_actions(self.transcript, repeats_turns)
        notes = self._goal_notes()
        evidence_fn = getattr(self.adapter, "goal_evidence", None)
        self.notify("ladder_call", turn=turn, trigger="+".join(ours))
        outcome = run_ladder(
            self.config, self.knowledge, self.model, seed=self.seed, turn=turn, location=observation.location,
            candidates=candidates, evidence=evidence_fn, spot=notes.get, mark=self._progress_mark(observation),
            repeats=repeats, repeats_turns=repeats_turns, about=self._place_of, trigger="+".join(ours),
        )
        info = outcome.info
        info.update(latency_s=outcome.latency_s, prompt_tokens=outcome.prompt_tokens,
                    completion_tokens=outcome.completion_tokens, calls=outcome.calls)
        record.extra["ladder"] = info
        if outcome.calls:
            record.latency_s = outcome.latency_s if record.latency_s is None else record.latency_s + outcome.latency_s
            record.prompt_tokens = _add(record.prompt_tokens, outcome.prompt_tokens)
            record.completion_tokens = _add(record.completion_tokens, outcome.completion_tokens)
        notices = [c.notice for c in outcome.changes if c.notice] + ([outcome.notice] if outcome.notice else [])
        self.knowledge_notice = _join_notices(self.knowledge_notice, notices)
        self.notify("ladder", turn=turn, trigger="+".join(ours), goal=info.get("goal"), outcome=info.get("outcome"),
                    rungs=[{k: r.get(k) for k in ("rung", "name", "answer", "outcome", "skipped") if k in r}
                           for r in info.get("rungs", [])],
                    changes=[c.line() for c in outcome.changes], notice=outcome.notice)
        rest = [t for t in triggers if t not in ("area", "escalation")]
        if not rest:
            return None
        reason = replace(pending.reason, area=0, untried=None, escalation=None, plan=None, plan_missing=False)
        return replace(pending, reason=reason, trigger="+".join(rest))

    # ----------------------------------------------------------- goal menu

    def _goal_menu(self, pending: _Pending, observation: Observation) -> _Pending | None:
        """Under ``goal_menu``: before the reflection an area notice or an escalation started, offer a closed
        choice of the next goal in place of the oldest goal held long enough (module docstring, "Goal
        menu"). Returns the pending reflection still to run: the whole one when nothing changed, one for
        the other triggers when a pick changed the goals, or None."""
        triggers = pending.trigger.split("+")
        ours = [t for t in triggers if t in ("area", "escalation")]
        if not ours or self.knowledge is None:
            return pending
        record = pending.record
        turn = record.turn
        p = self.config.prompt
        trigger = "+".join(ours)
        info: dict[str, Any] = {"offered": False, "trigger": trigger}
        record.extra["goal_menu"] = info
        kb = self.knowledge
        old_enough = [g for g in kb.goals if (st := kb.goal_stamp(g)) is not None and turn - st.turn >= p.menu_min_age
                      and not pinned_copy(kb, g)]
        if not old_enough:
            info["why_not"] = "too_young"
            return pending
        # A goal the game keeps showing news about is being chased, not stalled on (WP7.89, item 125).
        chased = {g: news for g in old_enough if (news := chase_news(g, turn, self._menu_log)) is not None}
        if chased:
            info["chased"] = [{"goal": g, **news} for g, news in chased.items()]
            old_enough = [g for g in old_enough if g not in chased]
            if not old_enough:
                info["why_not"] = "chase"
                return pending
        if self._menu_turn is not None and turn - self._menu_turn < p.menu_gap:
            info.update(why_not="gap", last_menu=self._menu_turn)
            return pending
        goal = oldest_goal(kb, old_enough)
        stamp = kb.goal_stamp(goal)
        info["goal"] = goal
        # The texts of the prompt of the turn the notice was shown on: the candidates are made only from them.
        switches = self.config.help
        prompt_text = record.prompt or ""
        items: list[Any] = []
        make = getattr(self.adapter, "goal_candidates", None)
        if callable(make):
            try:
                items = list(make(
                    target=record.extra.get("target_text") if switches.explore_target else None,
                    asked=record.extra.get("asked_text") if switches.asked_line else None,
                    untried=pending.reason.untried, location=record.extra.get("location"), prompt_text=prompt_text,
                    reach_text=bool(switches.pathfinder and record.extra.get("untried_reach_text") is not None),
                ) or [])
            except Exception as exc:  # candidates are help; a failure means none
                info["candidates_error"] = f"{type(exc).__name__}: {exc}"
                items = []
        pool = [c for c in (Candidate.from_json(i) for i in items if isinstance(i, dict)) if c is not None]
        candidates, dropped = choose_candidates(pool, prompt_text, held_goals(kb), p.menu_candidates)
        info["dropped"] = dropped
        if not candidates:
            info["why_not"] = "no_candidates"
            return pending
        records = [{"turn": r["turn"], "note": r["notes"].get(goal), "novel": r["novel"], "held": True}
                   for r in self._menu_log]
        stall, stall_facts = stall_sentence(goal, stamp.turn if stamp is not None else None, turn, records)
        notes = self._goal_notes() if switches.goal_check else None
        messages, text = menu_prompt(location=observation.location, goal=goal, stall=stall, candidates=candidates,
                                     knowledge=kb, turn=turn, notes=notes)
        letters = menu_letters(candidates)
        seed = call_seed(self.seed, turn, GOAL_MENU_SEED_OFFSET)
        info.update(offered=True, age=None if stamp is None else turn - stamp.turn, stall=stall,
                    stall_facts=stall_facts, candidates=[asdict(c) for c in candidates],
                    menu={letters[0]: "keep", **{letters[i + 1]: c.text for i, c in enumerate(candidates)},
                          letters[-1]: "own"},
                    prompt=text, seed=seed, raw=None, pick=None, picked=None, text=None, changes=[], notice=None,
                    reflection_skipped=False)
        self._menu_turn = turn
        self.notify("menu_call", turn=turn, trigger=trigger, goal=goal)
        thinking = {"thinking": "off"} if self.config.model.thinking != "off" else {}
        changes: list[Change] = []
        try:
            response = self.model.complete(messages, seed=seed, schema=None, max_tokens=p.menu_max_tokens, **thinking)
        except ModelError as exc:
            info["error"] = exc.as_record()
            response = None
        if response is not None:
            info.update(raw=response.text, truncated=response.truncated, latency_s=response.latency_s,
                        prompt_tokens=response.prompt_tokens, completion_tokens=response.completion_tokens)
            record.latency_s = response.latency_s if record.latency_s is None else record.latency_s + response.latency_s
            record.prompt_tokens = _add(record.prompt_tokens, response.prompt_tokens)
            record.completion_tokens = _add(record.completion_tokens, response.completion_tokens)
            try:
                letter, own = parse_pick(response.text, letters, truncated=response.truncated)
            except BadPick as bad:
                info.update(invalid_reason=bad.reason, message=bad.message)
            else:
                kind, chosen, cand = menu_option(letter, goal, candidates)
                if kind == "own":
                    chosen = own
                info.update(pick=letter, picked=kind, text=chosen, source=cand.source if cand is not None else None)
                if kind != "keep" and chosen:
                    changes = kb.menu_replace(goal, chosen, turn, place=observation.location, about=self._place_of)
                    info["changes"] = [c.to_json() for c in changes]
                    if any(c.applied for c in changes):
                        info["notice"] = chosen_text(kb.goals[0] if kb.goals else chosen, goal)
                        info["reflection_skipped"] = True
                    else:
                        info["refused"] = [c.reason for c in changes]
        if info["notice"]:
            self.knowledge_notice = _join_notices(self.knowledge_notice, [info["notice"]])
        self.notify("menu", turn=turn, trigger=trigger, goal=goal, pick=info.get("pick"), picked=info.get("picked"),
                    text=info.get("text"), changes=[c.line() for c in changes], notice=info["notice"],
                    reflection_skipped=info["reflection_skipped"])
        if not info["reflection_skipped"]:
            return pending
        rest = [t for t in triggers if t not in ("area", "escalation")]
        if not rest:
            return None
        reason = replace(pending.reason, area=0, untried=None, escalation=None, plan=None, plan_missing=False)
        return replace(pending, reason=reason, trigger="+".join(rest))

    def _reflect(self, pending: _Pending, observation) -> None:
        assert self.knowledge is not None
        record = pending.record
        turn = record.turn
        escalation = pending.reason.escalation
        if escalation is not None:  # the stretch the escalation describes
            recount = [t for t in self.transcript if t.turn > turn - escalation.turns]
        else:  # since the last reflection that worked
            recount = [t for t in self.transcript if t.turn > self._looked_back_turn]
        reason = pending.reason
        was = record.extra.get("location")  # where the player was when the notice was made, before the act
        if reason.untried and was and was != observation.location:
            reason = replace(reason, untried_place=was)  # the list names tiles of that place, not of this one
        goal_notes = self._goal_notes()
        # Goal review (goal_review): every goal and side goal gets a verdict; see _apply_review.
        targets = self.knowledge.review_targets(self.config.help.side_goals) if self.config.help.goal_review else []
        review_ctx = self._review_context(record) if targets else None
        # the claims of what the reflection shows (WP8.38, WP8.41): found and logged as on a turn
        claims = self._claim_checker(turn)
        prompt = build_reflection_prompt(
            self.config, self.adapter_text, observation, self.knowledge, recount, reason, turn=turn,
            goal_notes=goal_notes, place_spots=self._place_spots(observation.location), review=review_ctx, tips=[e.tip for e in self.tips.shown_at(observation.location)],
            game_knowledge=self._game_knowledge() if self.config.help.game_knowledge else None,
            step_text=None if self.steps is None else self.steps.reflection_text(turn),
            claims=claims,
            progress=self._progress_record(turn),
        )
        moved = self._entries_shown(prompt, turn)
        place_notes = self.config.help.place_notes
        character = bool(getattr(self.config.help, "character", False))
        intent = self.steps is not None
        schema = (reflection_schema(place_notes=place_notes, review=bool(targets), character=character, intent=intent)
                  if self.config.model.json_schema else None)
        review_info: dict[str, Any] = {}
        answers: dict[tuple[str, str], Verdict] = {}
        problems: dict[tuple[str, str], tuple[str, object]] = {}
        at_limit: set[tuple[str, str]] = set()
        plans: dict[tuple[str, str], str | None] = {}
        followup = False
        if targets:
            assert review_ctx is not None
            for kind, _, goal in targets:
                record_of = self.knowledge.goal_review(kind, goal)
                plans[(kind, goal)] = record_of.plan if record_of else None
                if self.knowledge.at_review_limit(kind, goal, review_ctx.limit, review_ctx.progressed,
                                                  review_ctx.now, review_ctx.min_turns):
                    at_limit.add((kind, goal))
            review_info = {
                "limit": review_ctx.limit, "progressed": review_ctx.progressed, "stretch": dict(self._stretch),
                "since_new": review_ctx.since_new,
                "at_limit": [label for kind, label, goal in targets if (kind, goal) in at_limit],
                "targets": [{"kind": kind, "label": label, "goal": goal} for kind, label, goal in targets],
                "followup": False, "stray": [],
            }
        max_tokens = self.config.prompt.reflection_max_tokens
        info: dict[str, Any] = {
            "trigger": pending.trigger,
            "event": pending.reason.event,
            "turns_covered": pending.reason.turns,
            "prompt": prompt.text,
            "raw": None,
            "thinking": None,
            "truncated": False,
            "reasoning": None,
            "invalid_reason": None,
            "attempts": [],
            "changes": [c.to_json() for c in moved],
            "seeds": [],
            "latency_s": None,
            "prompt_tokens": None,
            "completion_tokens": None,
            "model_calls": [],
        }
        if escalation is not None:
            info["escalation"] = {"number": escalation.number, "turns_shown": len(recount)}
        if claims.found:
            info["claims"] = claims.to_json()  # logged whatever claim_check says, as a turn's (WP8.41)
        if claims.persons:
            info["person_notes"] = claims.persons   # WP7.74
        self.notify("reflection_call", turn=turn, trigger=pending.trigger)
        messages = prompt.messages
        latency = 0.0
        answered = False
        prompt_tokens: int | None = None
        completion_tokens: int | None = None
        parsed = None
        thinking, why = self._reflection_thinking(pending.trigger)
        for attempt in range(2):
            seed = call_seed(self.seed, turn, REFLECTION_SEED_OFFSET + attempt)
            info["seeds"].append(seed)
            try:
                response = self.model.complete(messages, seed=seed, schema=schema, max_tokens=max_tokens,
                                               **({} if thinking is None else {"thinking": thinking}))
            except ModelError as exc:
                info["model_calls"].append({"error": exc.as_record()})
                info["invalid_reason"] = f"model_error:{exc.kind}"
                break
            answered = True
            latency += response.latency_s
            prompt_tokens = _add(prompt_tokens, response.prompt_tokens)
            completion_tokens = _add(completion_tokens, response.completion_tokens)
            asked = self.config.model.thinking if thinking is None else thinking
            info["model_calls"].append(_call_info(response, asked, why))
            info["raw"] = response.text
            info["thinking"] = response.thinking or None
            info["truncated"] = response.truncated
            ran_long = _thinking_ran_long(response, asked, cap=self._thinking_cap(asked), reply_cap=max_tokens)
            if ran_long is not None:  # as for a play call: once more with thinking off, saying why
                info["invalid_reason"] = "thinking_cut"
                info.setdefault("thinking_cut", []).append(_cut_info(response, ran_long, attempt))
                if attempt == 0:
                    info["attempts"].append(_attempt(response, "thinking_cut").to_json())
                    messages = [
                        *messages,
                        {"role": "assistant", "content": response.text or "(empty reply)"},
                        {"role": "user", "content": THINKING_CUT_RETRY},
                    ]
                    thinking, why = "off", "retry_after_cut"
                continue
            try:
                if followup:  # the answer to "these goals have no usable verdict"
                    items, plan = parse_review_reply(response.text, truncated=response.truncated,
                                                     rescue=self.config.prompt.reply_rescue)
                    asked = [t for t in targets if (t[0], t[2]) in problems]
                    more, still, stray = resolve_review(items, asked, at_limit=at_limit, plans=plans,
                                                        top_next=plan or (parsed.next if parsed else None), by="retry",
                                                        limit_mode=review_ctx.limit_mode)
                    answers.update(more)
                    problems = {k: v for k, v in problems.items() if k not in more}
                    for key, why in still.items():
                        if key in problems and why[0] != "no_verdict":
                            problems[key] = why   # what was wrong with the second try, when it tried
                    review_info["stray"] += stray
                    info["invalid_reason"] = None
                    break
                parsed = parse_reflection(
                    response.text, truncated=response.truncated, side_goals=self.config.help.side_goals,
                    place_notes=place_notes, rescue=self.config.prompt.reply_rescue, review=bool(targets),
                    character=character, intent=intent,
                )
                if parsed.rescued:
                    info["rescued"] = True
                info["invalid_reason"] = None
                if targets:
                    answers, problems, stray = resolve_review(parsed.review or (), targets, at_limit=at_limit,
                                                              plans=plans, top_next=parsed.next,
                                                              limit_mode=review_ctx.limit_mode)
                    review_info["stray"] += stray
                    self._done_as_verdicts(parsed.done, targets, answers, problems, review_info)
                    if problems and attempt == 0:
                        # One follow-up asking only for the goals left without a usable verdict, in place of
                        # the one retry an invalid reply gets: the rest of this answer is kept.
                        info["attempts"].append(_attempt(response, "review_incomplete").to_json())
                        missing = [(kind, label, problems[(kind, goal)][0], _sent_verdict(problems[(kind, goal)][1]),
                                    plans.get((kind, goal))) for kind, label, goal in targets if (kind, goal) in problems]
                        messages = [
                            *messages,
                            {"role": "assistant", "content": response.text or "(empty reply)"},
                            {"role": "user", "content": review_retry_text(missing)},
                        ]
                        followup = True
                        review_info["followup"] = True
                        continue
                break
            except InvalidReply as invalid:
                info["invalid_reason"] = invalid.reason
                if followup:   # the answer kept from the first reply stands; the goals left stay unreviewed
                    review_info["followup_invalid"] = invalid.reason
                    review_info["followup_raw"] = response.text
                    break
                if attempt == 0:
                    info["attempts"].append(
                        Attempt(
                            raw=response.text,
                            invalid_reason=invalid.reason,
                            thinking=response.thinking or None,
                            truncated=response.truncated,
                            latency_s=response.latency_s,
                            prompt_tokens=response.prompt_tokens,
                            completion_tokens=response.completion_tokens,
                        ).to_json()
                    )
                    messages = [
                        *messages,
                        {"role": "assistant", "content": response.text or "(empty reply)"},
                        {"role": "user", "content": retry_reflection_message(invalid, response.text, response.thinking)},
                    ]

        changes = []
        if parsed is not None and followup and info["invalid_reason"]:
            review_info["followup_invalid"] = info["invalid_reason"]   # e.g. the follow-up's thinking ran long
            info["invalid_reason"] = None
        if parsed is not None:
            info["reasoning"] = parsed.reasoning
            parsed, examples, example_notice = without_examples(parsed)   # WP8.59
            if examples:
                info["examples_dropped"] = examples
            shown = shown_every_turn(self.config.help, observation)  # the facts this reflection was shown
            goals_shown = list(self.knowledge.goals)   # as the reflection numbered them, for the step (WP8.58)
            if targets:
                changes, notices = self._apply_review(parsed, targets, answers, problems, review_info, turn,
                                                      review_ctx, shown, observation, at_limit)
            else:
                notices = []
                seen = (self._game_text(record.extra.get("seen_text") or (), observation.dialog_text)
                        if self.config.help.goal_ladder else None)
                changes = self.knowledge.apply(
                    parsed.goals, parsed.remember, turn, side_goals=parsed.side_goals, set_aside=parsed.set_aside,
                    shown=shown, place=observation.location, done=parsed.done, about=self._place_of,
                    next_text=parsed.next, next_start=turn + 1, seen=seen,
                )
            if place_notes:
                changes += self.knowledge.apply_place(
                    observation.location, parsed.place_note, turn, drop=parsed.drop_place_notes, shown=shown
                )
            if character:
                changes += self._reflect_character(parsed, turn, observation, info)
            if intent:   # help.intent: after the goals, as for a reply
                step_changes, step_notices = self._apply_step(parsed.step, parsed.step_problem, turn,
                                                              observation.location, by="reflection",
                                                              shown_goals=goals_shown)
                notices = [*notices, *step_notices]
                if step_changes:
                    info["step"] = step_changes
            info["changes"] = [c.to_json() for c in (*moved, *changes)]
            if parsed.side_goals_problem:
                info["side_goals_problem"] = parsed.side_goals_problem
            if parsed.set_aside_problem:
                info["set_aside_problem"] = parsed.set_aside_problem
            for key in ("place_note_problem", "drop_place_notes_problem", "done_problem", "next_problem", "writes_cut"):
                if getattr(parsed, key):
                    info[key] = getattr(parsed, key)
            self.knowledge_notice = _join_notices(self.knowledge_notice, [c.notice for c in changes if c.notice] + notices
                                                  + ([example_notice] if example_notice else []))
            self.result.reflections += 1
            self._looked_back_turn = turn  # the next ordinary reflection recounts the turns after this one
            self._stretch = {"turns_new": 0, "turns_counted": 0, "milestones": 0}
        else:
            self.result.reflection_failures += 1
        self.last_reflection_turn = turn
        if answered:
            info["latency_s"] = latency
            info["prompt_tokens"] = prompt_tokens
            info["completion_tokens"] = completion_tokens
            record.latency_s = latency if record.latency_s is None else record.latency_s + latency
            record.prompt_tokens = _add(record.prompt_tokens, prompt_tokens)
            record.completion_tokens = _add(record.completion_tokens, completion_tokens)
        if review_info:
            info["review"] = review_info
        record.extra["reflection"] = info
        self.notify(
            "reflection",
            turn=turn,
            trigger=pending.trigger,
            reasoning=info["reasoning"],
            changes=[c.line() for c in changes],
            invalid_reason=info["invalid_reason"],
            latency_s=info["latency_s"],
        )
        for c in changes:
            if c.kind == "character":   # after the reflection event, so a watcher shows it under that look back
                self.notify("character", turn=turn, text=c.new, old=c.old, by="reflection", cut=c.cut, latency_s=None)

    # ------------------------------------------------------------ character

    def _character_step(self, turn: int, observation: Observation) -> dict[str, Any] | None:
        """``help.character``: before the first model turn of a trial whose knowledge base holds no character
        sheet, ask the model to write one (``harness.core.character.write_sheet``). Once per trial; it never
        ends the trial and presses nothing. Returns the call's record for the turn's extra, None when no call
        was made."""
        if not getattr(self.config.help, "character", False) or self.knowledge is None or self._character_tried:
            return None
        self._character_tried = True
        if self.knowledge.character is not None:  # a resume whose memory holds one
            return None
        cfg = self.config.character
        png = None
        if self.config.help.screenshot and observation.screenshot is not None:
            try:
                png = _upscale_png(observation.screenshot, self.config.prompt.upscale)
            except Exception:
                png = None
        self.notify("character_call", turn=turn)
        saved = getattr(self.model, "on_delta", None)
        if saved is not None:
            self.model.on_delta = None  # not the model's thought for this turn: keep it out of the stream
        model = _NoThinking(self.model) if self.config.help.thinking_on_demand else self.model
        try:
            outcome = write_sheet(model, cfg, screenshot_png=png,
                                  seed_for=lambda attempt: call_seed(self.seed, turn, CHARACTER_SEED_OFFSET + attempt))
        finally:
            if saved is not None:
                self.model.on_delta = saved
        info: dict[str, Any] = {"turn": turn, "written": False, "failure": outcome.failure, **outcome.info}
        change = None
        if outcome.sheet is not None:
            change = self.knowledge.set_character(outcome.sheet, turn, cfg.sheet_tokens, by="start",
                                                  place=observation.location)
        if change is not None:
            info.update(written=True, text=change.new, cut=change.cut, change=change.to_json())
            if change.dropped:
                info["name_dropped"] = list(change.dropped)  # the game names the player (WP8.22)
            self.notify("character", turn=turn, text=change.new, old=None, by="start", cut=change.cut,
                        latency_s=info.get("latency_s"))
        else:
            self.notify("character_failed", turn=turn, reason=outcome.failure or "no sheet")
        _character_log(self.trial.path, {"kind": "sheet", **info})
        return info

    def _reflect_character(self, parsed: Any, turn: int, observation: Observation, info: dict[str, Any]) -> list[Change]:
        """A reflection's ``character``: the whole new sheet, applied (cut to ``[character] sheet_tokens``) and
        written to ``character.jsonl``. A sheet that could not be used is noted in the reflection's record."""
        assert self.knowledge is not None
        if parsed.character_problem:
            info["character_problem"] = parsed.character_problem
        if parsed.character is None:
            return []
        change = self.knowledge.set_character(parsed.character, turn, self.config.character.sheet_tokens,
                                              by="reflection", place=observation.location)
        if change is None:
            return []
        _character_log(self.trial.path, {"kind": "rewritten", "turn": turn, "old": change.old, "text": change.new,
                                         "cut": change.cut, "trigger": info.get("trigger"),
                                         **({"name_dropped": list(change.dropped)} if change.dropped else {})})
        return [change]

    def _character_payload(self) -> dict[str, Any]:
        """The character sheet for ``turn_start``'s knowledge, only while there is one (``help.character``)."""
        sheet = self.knowledge.character if self.knowledge is not None else None
        return {"character": sheet.text} if sheet is not None else {}

    @staticmethod
    def _done_as_verdicts(done, targets, answers, problems, review_info) -> None:
        """Under ``goal_review``: an item of the reply's ``done`` that names a goal left without a usable
        verdict is that goal's verdict ``done`` (the model said it); one that names a goal with a verdict is
        ignored (the verdict decides). Items naming no goal reviewed are left for ``finish`` (goals set aside)."""
        texts = [(kind, goal) for kind, _, goal in targets]
        used, ignored = [], []
        for item in done or ():
            index = match_goal(item, [g for _, g in texts])
            if index is None:
                continue
            key = texts[index]
            if key in answers:
                ignored.append(item)
                continue
            label = next(lb for k, lb, g in targets if (k, g) == key)
            answers[key] = Verdict(key[0], label, key[1], "done", by="done_field", raw=item)
            problems.pop(key, None)
            used.append(item)
        if used:
            review_info["done_as_verdict"] = used
        if ignored:
            review_info["done_ignored"] = ignored

    def _apply_review(self, parsed, targets, answers, problems, review_info, turn, ctx, shown, observation,
                      at_limit=frozenset()):
        """Apply a reflection under ``goal_review``: first what is not about the goals held (``set_aside``,
        ``done`` for goals set aside, ``remember``, ``next``), as ``KnowledgeBase.apply``, then the review
        (``KnowledgeBase.apply_review``): every goal with no usable verdict is kept as ``unreviewed``, and the
        model is told so; with ``prompt.goal_review_limit`` ``drop`` a goal at the limit with no ``done`` or
        ``drop`` is ``forced``: the harness sets it aside and the model is told what and why
        (``forced_aside_text``). ``goals`` and ``side_goals`` only add. Returns the changes and the notices."""
        texts = [g for _, _, g in targets]
        done_rest = [d for d in parsed.done if match_goal(d, texts) is None]
        plan = parsed.next or next((v.plan for v in answers.values() if v.plan), None)
        changes = self.knowledge.apply(
            None, parsed.remember, turn, set_aside=parsed.set_aside, shown=shown, place=observation.location,
            done=done_rest, about=self._place_of, next_text=plan, next_start=turn + 1,
        )
        verdicts: list[Verdict] = []
        notices: list[str] = []
        forced_before = [f.text for f in self.knowledge.forced_off]
        for kind, label, goal in targets:
            v = answers.get((kind, goal))
            if v is None and ctx.limit_mode == "drop" and (kind, goal) in at_limit:
                why, raw = problems.get((kind, goal), ("no_verdict", None))
                v = Verdict(kind, label, goal, "forced", why=why, by="harness", raw=raw)
                record_of = self.knowledge.goal_review(kind, goal)
                notices.append(forced_aside_text(kind, label, goal, record_of.streak if record_of else 0,
                                                 self.config.help))
            elif v is None:
                why, raw = problems.get((kind, goal), ("no_verdict", None))
                v = Verdict(kind, label, goal, "unreviewed", why=why, raw=raw)
                name = f"goal {label}" if kind == GOAL else f"side goal {label}"
                notices.append(f'Your review gave no usable verdict for {name} ("{_short_goal(goal)}"), so it was kept.')
            verdicts.append(v)
        review_changes, ignored = self.knowledge.apply_review(
            verdicts, turn, progressed=ctx.progressed, add_goals=parsed.goals,
            add_side=parsed.side_goals if self.config.help.side_goals else None,
            place=observation.location, about=self._place_of,
        )
        for item in ignored:
            if item["why"] == "full":
                notices.append(f'"{_short_goal(str(item["goal"]))}" was not added: you hold as many goals as fit.')
        review_info["verdicts"] = [v.to_json() for v in verdicts]
        review_info["unreviewed"] = [v.label for v in verdicts if v.verdict == "unreviewed"]
        review_info["forced"] = [v.label for v in verdicts if v.verdict == "forced"]
        cleared = [t for t in forced_before if ctx.progressed]
        if cleared:
            review_info["forced_cleared"] = cleared
        if ignored:
            review_info["ignored_goals"] = ignored
        if parsed.review_problem:
            review_info["review_problem"] = parsed.review_problem
        return changes + review_changes, notices

    # ----------------------------------------------------------------- story

    def _log(self, record: TurnRecord, frame: Any = None) -> None:
        """Write a turn record to the trial log and show it to the story (if there is one)."""
        self.trial.log_turn(record, frame)
        if self.story is not None:
            self.story.add_record(record)
        self.recap.add_record(record)   # never raises; the harness's recap of a stretch it closes is built here
        self._fed = record

    def _recap_step(self) -> None:
        """Between turns, with ``prompt.recap_source`` model under ``help.recap``: ask the model for the recap
        of each stretch that has closed (the story call in its recap style). A failure keeps the harness's
        recap for that stretch. Reads and writes no game state."""
        while self._recap_model and not self.should_stop():
            due = self.recap.next_due()
            if due is None:
                return
            stretch, recap = due
            try:
                self._recap_write(stretch, recap)
            except Exception as exc:  # a recap never ends a trial
                self.recap.model_done(recap, None, f"error:{type(exc).__name__}", None)
                print(f"[harness] the recap could not be written: {type(exc).__name__}: {exc}", file=sys.stderr)

    def _recap_write(self, stretch: Stretch, recap: Recap) -> None:
        last = stretch.last_turn
        cfg = StoryConfig(interval_turns=self.config.prompt.recap_turns, max_tokens=self.config.prompt.recap_max_tokens,
                          digest_tokens=self.config.story.digest_tokens, recent_entries=2)
        allow = self.recap.allow   # the digest holds only what the switches show the model (WP8.41)
        earlier = [StoryEntry(r.first_turn, r.last_turn, r.places if allow is None or "facts" in allow else [],
                              r.model, "") for r in self.recap.recaps
                   if r.model and r.last_turn < stretch.first_turn]
        saved = getattr(self.model, "on_delta", None)
        if saved is not None:
            self.model.on_delta = None  # not the model's thought for this turn: keep it out of the stream
        model = _NoThinking(self.model) if self.config.help.thinking_on_demand else self.model
        try:
            outcome = write_entry(model, cfg, screen_stretch(stretch, allow), earlier, style="recap",
                                  seed_for=lambda attempt: call_seed(self.seed, last, STORY_SEED_OFFSET + attempt))
        finally:
            if saved is not None:
                self.model.on_delta = saved
        text = outcome.entry.text if outcome.entry is not None else None
        self.recap.model_done(recap, text, None if text else (outcome.failure or "no reply"), outcome.info)

    def _story_step(self, *, final: bool = False) -> None:
        """Between turns: write the entries for the stretches that have closed (and, at the end of a
        trial, for the turns still open). A person's Ctrl-C skips the calls; the open turns are kept in
        the checkpoint's sidecar. Reads and writes no game state."""
        story = self.story
        if story is None:
            return
        while final or not self.should_stop():
            stretch = story.next_due()
            if stretch is None:
                if not final:
                    return
                final = False  # the open stretch is the last one
                stretch = story.take_final()
                if stretch is None:
                    return
            try:
                self._story_write(stretch)
            except Exception as exc:  # the story is a nicety: it never ends a trial
                print(f"[harness] the story could not be written: {type(exc).__name__}: {exc}", file=sys.stderr)
                return

    def _story_write(self, stretch: Stretch) -> None:
        assert self.story is not None
        first, last = stretch.first_turn, stretch.last_turn
        self.notify("story_call", turn=last, first_turn=first, last_turn=last)
        saved = getattr(self.model, "on_delta", None)
        if saved is not None:
            self.model.on_delta = None  # the story is not the model's thought for this turn: keep it out of the stream
        # Under thinking on demand a story call never thinks; otherwise it asks for model.thinking as before.
        model = _NoThinking(self.model) if self.config.help.thinking_on_demand else self.model
        try:
            outcome = write_entry(
                model, self.config.story, stretch, self.story.entries,
                seed_for=lambda attempt: call_seed(self.seed, last, STORY_SEED_OFFSET + attempt),
                **({"character": self.knowledge.character.text}
                   if getattr(self.config.help, "character", False) and self.knowledge is not None
                   and self.knowledge.character is not None else {}),
            )
        finally:
            if saved is not None:
                self.model.on_delta = saved
        if outcome.entry is None:
            self.result.story_failures += 1
            self.story.add_failure(stretch, outcome.failure or "no reply", outcome.info)
            self.notify("story_failed", turn=last, first_turn=first, last_turn=last, reason=outcome.failure)
            return
        self.result.story_entries += 1
        self.story.add_entry(outcome.entry)
        self.notify(
            "story", turn=last, first_turn=first, last_turn=last, places=list(outcome.entry.places),
            text=outcome.entry.text, written_at=outcome.entry.written_at, latency_s=outcome.info.get("latency_s"),
            entries=len(self.story.entries),
        )

    # ----------------------------------------------- milestones, checkpoints

    def _judge(self) -> bool:
        """End the trial on the scenario's milestones reached so far: ``failed`` on a fail
        milestone (checked first, so a turn that reaches both fails), ``passed`` on the pass
        milestone. True when either ended it."""
        reached = self.result.milestones
        if any(name in reached for name in self.scenario.fail_milestones):
            self.result.end_reason = "failed"
        elif self.scenario.pass_milestone and self.scenario.pass_milestone in reached:
            self.result.end_reason = "passed"
        else:
            return False
        return True

    def _note_milestones(self, turn: int) -> list[str]:
        new = [
            name for name in self.adapter.milestones()
            if name not in self.result.milestones and name not in self.prior_milestones
        ]
        for name in new:
            self.result.milestones[name] = turn
            self.trial.add_milestone(name, turn)
        return new

    def _inherit_stuck(self, checkpoint: Path) -> None:
        """A trial resumed with its memory also keeps what the stuck detector had met by the
        save (progress and novelty tokens), so ground covered before is not new again. Its
        counters start at zero. A save without that record, or with one that cannot be read,
        starts the detector empty."""
        try:
            sidecar = json.loads(checkpoint.with_name(checkpoint.name + LOOP_SUFFIX).read_text(encoding="utf-8"))
            self.detector.inherit_seen(sidecar["stuck"])
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def _inherit_explore(self, checkpoint: Path) -> None:
        """A trial resumed with its memory also keeps the explore action's window as the checkpoint saved it
        (turns still offered, windows opened). A save without that record, or one that cannot be read,
        starts with it closed."""
        try:
            sidecar = json.loads(checkpoint.with_name(checkpoint.name + LOOP_SUFFIX).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if isinstance(sidecar, dict):
            self.explore_window.load(sidecar.get("explore"))
            self.claim_tests.load(sidecar.get("claim_test"))   # help.claim_test (WP8.43); absent: as new
            self.journeys.load(sidecar.get("journey"))   # the go_to trip under way (WP8.47); absent: none

    def _inherit_menu(self, checkpoint: Path) -> None:
        """A trial resumed with its memory also keeps the turn of the last goal menu (``goal_menu``), so the
        gap (``prompt.menu_gap``) holds across the resume. A save without it has had no menu. The clues'
        repeat record (WP8.39) comes along the same way."""
        try:
            sidecar = json.loads(checkpoint.with_name(checkpoint.name + LOOP_SUFFIX).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        last = (sidecar.get("goal_menu") or {}).get("last") if isinstance(sidecar, dict) else None
        if isinstance(last, int) and not isinstance(last, bool):
            self._menu_turn = last
        shown = sidecar.get("clues_shown") if isinstance(sidecar, dict) else None    # WP8.39: the repeat record
        if isinstance(shown, dict):
            self.clue_index.shown.update({str(k): v for k, v in shown.items() if isinstance(v, int)})

    def _hints_state(self, turn: int) -> list[dict[str, Any]]:
        """The hints a checkpoint after ``turn`` keeps: those still being shown, and those given but not
        yet shown (they will be shown on turn ``turn + 1``)."""
        kept = [h.to_json() for h in self._active_hints if h.shown < h.limit(self.config.prompt.hint_turns)]
        queued = [{"turn": turn + 1, "text": text, "shown": 0} for text in self._hints]
        if queued and self._hint_turns is not None:
            for q in queued:
                q["turns"] = self._hint_turns
        for q in queued if self._hint_places else ():
            q["places"] = list(self._hint_places)
        return kept + queued

    def _inherit_hints(self, checkpoint: Path) -> None:
        """A trial resumed with its memory also keeps the hints the checkpoint was still showing, with
        the count of times each was shown. A save without that record, or one that cannot be read, has none."""
        try:
            sidecar = json.loads(checkpoint.with_name(checkpoint.name + LOOP_SUFFIX).read_text(encoding="utf-8"))
            items = sidecar.get("hints", [])
        except (OSError, ValueError, AttributeError):
            return
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict):
                continue
            turn, text, shown = item.get("turn"), item.get("text"), item.get("shown", 0)
            turns = item.get("turns")
            if not (isinstance(turns, int) and not isinstance(turns, bool) and turns >= 1):
                turns = None
            limit = self.config.prompt.hint_turns if turns is None else turns
            if (isinstance(turn, int) and not isinstance(turn, bool) and isinstance(text, str) and text.strip()
                    and isinstance(shown, int) and not isinstance(shown, bool) and 0 <= shown < limit):
                self._active_hints.append(_ActiveHint(turn, text.strip(), shown, inherited=True, turns=turns,
                                                      places=tuple(p for p in item.get("places") or () if isinstance(p, str))))

    def _hints_for_prompt(self, turn: int, location: str | None = None) -> tuple[str | None, list[dict[str, Any]], list[str]]:
        """The hint text for this turn's prompt, the list for ``extra["hints_shown"]`` and the texts of
        inherited hints shown for the first time in this trial. A hint is shown in ``prompt.hint_turns``
        prompts (turns the model answered); one given on an earlier turn carries its turn as a label,
        newest last, and the hints are joined with spaces. A hint with places is left out elsewhere."""
        limit = self.config.prompt.hint_turns
        active = [h for h in self._active_hints if h.shown < h.limit(limit) and h.here(location)]
        self._hints_elsewhere = [h for h in self._active_hints if h.shown < h.limit(limit) and not h.here(location)]
        parts = [h.text if h.turn == turn else f"(hint given on turn {h.turn}) {h.text}" for h in active]
        shown = [{"turn": h.turn, "text": h.text, "nth": h.shown + 1} for h in active]
        inherited = [h.text for h in active if h.inherited]
        for h in active:
            h.inherited = False
        return (" ".join(parts) or None), shown, inherited

    def _hints_payload(self, shown: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """For the watchers' ``turn_start`` (WP8.32): each hint shown in this prompt with ``nth`` (this is
        its nth prompt) and ``of`` (how many prompts it is shown in)."""
        limit = self.config.prompt.hint_turns
        limits = {(h.turn, h.text): h.limit(limit) for h in self._active_hints}
        return [{**h, "of": limits.get((h["turn"], h["text"]), limit)} for h in shown]

    def _count_hint_shows(self, record: TurnRecord, shown: list[dict[str, Any]]) -> None:
        """After the model call: the hints shown in that prompt each count one more show, unless the server
        never answered (then the model has not seen them: ``extra["hints_uncounted"]``), and those shown
        ``prompt.hint_turns`` times are done. A hint kept back because the player is in another place counts too."""
        elsewhere, self._hints_elsewhere = self._hints_elsewhere, []
        if elsewhere:
            record.extra["hints_elsewhere"] = [{"turn": h.turn, "text": h.text, "places": list(h.places)} for h in elsewhere]
        if not shown and not elsewhere:
            return
        if (record.invalid_reason or "").startswith("model_error") and not record.reply_raw:
            record.extra["hints_uncounted"] = True
            return
        keys = {(h["turn"], h["text"]) for h in shown}
        for h in self._active_hints:
            if (h.turn, h.text) in keys or any(h is e for e in elsewhere):
                h.shown += 1
        self._active_hints = [h for h in self._active_hints if h.shown < h.limit(self.config.prompt.hint_turns)]

    def _count_step_show(self, record: TurnRecord) -> None:
        """``help.intent``, after the model call: a prompt the server never answered (as for hints) did not show
        the step, so its free turn on the expiry clock and its one-shot lines ("Back to your step", the
        expiry line) are put back for the next prompt (``extra["step"]["uncounted"]``, WP8.58)."""
        saved, self._step_saved = self._step_saved, None
        if self.steps is None or saved is None:
            return
        if (record.invalid_reason or "").startswith("model_error") and not record.reply_raw:
            self.steps.restore(saved)
            info = record.extra.get("step")
            if isinstance(info, dict):
                info["uncounted"] = True

    def _op_status(self, status: dict[str, Any]) -> None:
        """``status.json`` for a person at a shell, with the tips as ``operator DIR status`` lists them."""
        if self.tips.entries:
            status = {**status, "tips": [e.line() for e in self.tips.entries]}
        self.operator.status(status)

    def _tips_payload(self, location: str | None) -> dict[str, Any]:
        """``{"tips": [...]}`` for the observer while the book holds a tip (``TipEntry.view``)."""
        return {"tips": self.tips.listing(location)} if self.tips.entries or self.tips.changed else {}

    def _count_tip_shows(self, turn: int, record: TurnRecord, shown: list[TipEntry], location: str | None) -> None:
        """After the model call: the tips with ``turns`` shown in that prompt count one more show, unless the
        server never answered; those used up end, logged as ``tip_ended`` (not an intervention that helps)."""
        if not shown or ((record.invalid_reason or "").startswith("model_error") and not record.reply_raw):
            return
        ended = self.tips.count(shown)
        if not ended:
            return
        record.extra["tips_ended"] = [_tip_shown(e) for e in ended]
        for e in ended:
            self.trial.log_intervention(turn, "tip_ended", f"#{e.id} {e.tip.text}")
        self.notify("tips", turn=turn, tips=self.tips.listing(location),
                    note=f"tip{'s' if len(ended) > 1 else ''} ended: " + ", ".join(f"#{e.id}" for e in ended))

    def _inherit_tips(self, checkpoint: Path, turn: int) -> None:
        """A trial resumed with its memory keeps the tips the checkpoint's book held once the operator had
        changed them; each tip that differs from the config's own is logged as given again at ``turn`` (so the
        trial is assisted, as with a carried hint)."""
        try:
            sidecar = json.loads(checkpoint.with_name(checkpoint.name + LOOP_SUFFIX).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(sidecar, dict) or "tips" not in sidecar:
            return
        for e in self.tips.restore(sidecar["tips"]):
            kind = "tip" if e.tip.source == "operator" else ("tip_off" if not e.on else "tip_edit")
            self.trial.log_intervention(turn, kind, f"carried from {checkpoint.name}: {e.line()}")

    def _apply_tip(self, turn: int, kind: str, text: str) -> list[str] | None:
        """One of ``TIP_KINDS``: change the tip book. Returns the result lines, or None when refused (the
        refusal is logged and told, nothing changes)."""
        try:
            if kind == "tip":
                entry = self.tips.add(operator_tip(text, turn))
                result, detail, op = [f"added {entry.line()}"], entry.line(), {"tip": entry.to_json()}
            elif kind == "tip_edit":
                ref, rest = split_ref(text)
                ident = int(tip_ref(ref))
                before, after = self.tips.edit(ident, operator_tip(rest, turn), turn)
                result, detail = [f"edited {after.line()}"], after.line()
                op = {"before": before.to_json(), "tip": after.to_json()}
            elif kind in ("tip_on", "tip_off"):
                entry, changed = self.tips.set_on(int(tip_ref(text)), kind == "tip_on")
                word = "on" if kind == "tip_on" else "off"
                if not changed:
                    return self._refuse_tip(turn, kind, text, f"tip #{entry.id} is already {word}")
                result, detail, op = [f"turned {word} {entry.line()}"], entry.line(), {"tip": entry.to_json()}
            else:  # tip_remove
                gone = self.tips.remove(tip_ref(text, allow_all=True))
                if not gone:
                    return self._refuse_tip(turn, kind, text, "there are no tips to remove")
                result = [f"removed {e.line()}" for e in gone]
                detail, op = " | ".join(e.line() for e in gone), {"removed": [e.to_json() for e in gone]}
        except ValueError as exc:
            return self._refuse_tip(turn, kind, text, str(exc))
        self._carry_ops.append({"kind": kind, "text": text, **op})
        self._carry_intervention = Intervention(kind, detail)
        if kind in ("tip", "tip_edit"):
            self.detector.intervene("hint")  # new words from a human, as a hint is; turning one on or off is not
        self.trial.log_intervention(turn, kind, detail)
        return result

    def _refuse_tip(self, turn: int, kind: str, text: str, why: str) -> None:
        self._refuse(turn, kind, text, why)
        return None

    def _checkpoint(self, path: Path, turn: int, reason: str | None = None) -> None:
        self._write_checkpoint(path, turn)
        if reason in ("interval", "milestone"):
            line = self.event_saves.indexed(turn, path, reason,
                                            milestone=path.stem[len("milestone_"):] if reason == "milestone" else None)
            labels = list(line["labels"]) if line else []
        else:
            labels = []
        if reason is not None:
            self.notify("checkpoint", turn=turn, file=path.name, reason=reason, **({"labels": labels} if labels else {}))

    def _event_checkpoints(self, turn: int) -> bool | None:
        """At the end of ``turn``, before ``latest.state`` is rewritten: the event checkpoints this turn asks
        for (WP5.9; ``eventsaves.py``), from the core's stalls and the adapter's ``save_moments`` (optional).
        Returns whether the game now is a free start, as the adapter said (None: it did not say). Nothing
        here steps the emulator; with ``run.event_checkpoints`` off the adapter is not asked."""
        moments, self._core_moments = self._core_moments, []
        if not self.event_saves.enabled:
            return None
        free: bool | None = None
        ask = getattr(self.adapter, "save_moments", None)
        if callable(ask):
            try:
                got = ask() or {}
                free = got.get("free") if isinstance(got.get("free"), bool) else None
                moments += [m for m in (moment_from(x) for x in got.get("moments") or ()) if m is not None]
            except Exception as exc:  # a save is help for later, never a reason to lose the trial
                print(f"[harness] save_moments failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        interval_due = (turn % self.config.run.checkpoint_interval == 0
                        and self.result.end_reason not in ("passed", "failed", "error"))
        try:
            lines = self.event_saves.end_turn(
                turn, moments, free, write=lambda path: self._write_checkpoint(path, turn),
                latest_path=self.trial.latest_checkpoint_path, interval_due=interval_due)
        except OSError as exc:
            print(f"[harness] an event checkpoint was not written: {exc}", file=sys.stderr)
            return free
        for line in lines:
            if line.get("file") and line.get("kind") == "event":
                self.notify("checkpoint", turn=line["turn"], file=line["file"], reason="event", labels=list(line["labels"]))
        return free

    def _write_checkpoint(self, path: Path, turn: int, record: TurnRecord | None = None) -> None:
        """The adapter's checkpoint and the loop's sidecars (see the module docstring). ``record``: the record of
        ``turn`` when it is not logged yet (an operator's save during the turn); a record held for its reflection
        is found by itself. The recaps' sidecar then has that turn in it (WP8.41)."""
        self.adapter.save_checkpoint(path)
        sidecar: dict[str, Any] = {"turn": turn, "frames": self.frames, "stuck": self.detector.state()}
        hints = self._hints_state(turn)
        if hints:
            sidecar["hints"] = hints  # hints still being shown (``prompt.hint_turns``), kept by a resume
        if self.tips.changed:
            sidecar["tips"] = self.tips.state()  # the tips once the operator changed them (WP8.29), kept by a resume
        if self.config.help.explore_action:
            sidecar["explore"] = self.explore_window.state()  # the explore action's window, kept by a resume
        if getattr(self.config.help, "claim_test", False):
            sidecar["claim_test"] = self.claim_tests.state()  # the open offer, cooldowns and tests, kept by a resume
        journey = self.journeys.state()
        if journey is not None:
            sidecar["journey"] = journey  # the go_to trip under way (WP8.47), kept by a resume
        if self.config.help.goal_menu:
            sidecar["goal_menu"] = {"last": self._menu_turn}  # the goal menu's gap, kept by a resume
        if self.clue_index.shown:
            sidecar["clues_shown"] = dict(self.clue_index.shown)  # the clues' repeat record (WP8.39), kept by a resume
        if path.is_file():
            sidecar["state_sha1"] = file_sha1(path)
        game = self._save_info()
        if game:
            sidecar["game"] = game
        path.with_name(path.name + LOOP_SUFFIX).write_text(json.dumps(sidecar), encoding="utf-8")
        if self.knowledge is not None:
            # A checkpoint load keeps the live knowledge base; the copy is what a resumed run starts with.
            self.knowledge.save(path.with_name(path.name + KNOWLEDGE_SUFFIX))
        if self.notes.path is not None and self.notes.path.is_file():
            shutil.copyfile(self.notes.path, path.with_name(path.name + NOTES_SUFFIX))
        if self.story is not None:
            self.story.save_state(path.with_name(path.name + STORY_SUFFIX))
        unfed = record if record is not None else (self.pending.record if self.pending is not None else None)
        if unfed is None or unfed.turn != turn or unfed is self._fed:
            unfed = None
        try:
            self.recap.save_state(path.with_name(path.name + RECAP_SUFFIX), unfed)
        except Exception:  # a recap never ends a trial
            pass

    def _save_info(self) -> dict[str, Any]:
        """What the adapter says about the game now, for a save's listing (``save_info``, optional).
        It must only read; a failure here never touches the trial."""
        info = getattr(self.adapter, "save_info", None)
        if not callable(info):
            return {}
        try:
            data = info()
            json.dumps(data)
            return dict(data)
        except Exception:
            return {}

    def _latest(self, turn: int) -> None:
        """Rewrite ``latest.state`` through a temporary name, so a kill leaves the old one whole."""
        final = self.trial.latest_checkpoint_path
        tmp = final.with_name(".latest.tmp.state")
        self._write_checkpoint(tmp, turn)
        move_checkpoint(tmp, final)

    def _manual_save(self, turn: int, name: str, record: TurnRecord | None) -> dict[str, Any]:
        """The operator's ``save.txt``: a checkpoint, and a named save when a name was given.
        ``record`` is the turn just played (None while paused between turns)."""
        path = self.trial.manual_checkpoint_path(turn)
        n = 1
        while record is None and path.exists():  # saved again while paused after the same turn
            n += 1
            path = path.with_name(f"{self.trial.manual_checkpoint_path(turn).stem}-{n}.state")
        self._write_checkpoint(path, turn, record)
        self.event_saves.indexed(turn, path, "manual")
        info: dict[str, Any] = {"file": path.name, "name": name or None, "save": None, "error": None}
        if name:
            try:
                info["save"] = str(write_save(read_checkpoint(path), self.config.run.saves_dir, name))
            except (SaveError, OSError) as exc:
                info["error"] = str(exc)
                print(f"[harness] the save {name!r} was not made: {exc}", file=sys.stderr)
        if record is not None:
            record.extra["operator_save"] = info
        self.trial.log_intervention(turn, "save", name or path.name)
        self.notify("checkpoint", turn=turn, file=path.name, reason="manual", save_name=name or None, error=info["error"])
        return info

    # ------------------------------------------------- the operator console

    def _gate(self, turn: int) -> str:
        """The turn boundary before ``turn``: apply the operator's commands and hold while paused.
        Returns ``"model"`` (play ``turn`` with the model), ``"manual"`` (the operator's presses
        were written as ``turn``) or ``"stop"``. Waiting sleeps; it never steps the emulator."""
        self._loaded_this_turn = False
        while True:
            if self._save_waiting is not None and self._burst is None:
                name, self._save_waiting = self._save_waiting, None
                self._paused_save(turn, name)
            if not self._inbox:
                self._inbox.extend(self.operator.poll())
            while self._inbox:
                command = self._inbox[0]
                if self._burst is not None and command.kind not in ("press", "pause", "cards"):
                    return self._end_burst(turn)  # any other command ends the burst; it is applied next time
                if self._inspect is not None and command.kind not in INSPECT_KEEPS:
                    self._end_inspect(turn, f"put back before {command.kind}")  # the game first, then the command
                self._inbox.popleft()
                if command.kind == "cards":
                    self._send_cards(turn, asked=True)
                elif command.kind == "inspect_start":
                    self._start_inspect(turn)
                elif command.kind == "inspect_press":
                    buttons, bad = _parse_buttons(command.detail)
                    if bad:
                        self._refuse(turn, "inspect_press", command.detail, f"not a button: {', '.join(bad)}")
                    if not buttons:
                        continue
                    if len(buttons) > 1:  # one press at a time; the rest stays first in the queue
                        self._inbox.appendleft(Command("inspect_press", " ".join(b.value for b in buttons[1:])))
                    self._inspect_press(turn, buttons[0])
                elif command.kind == "inspect_end":
                    if self._inspect is None:
                        self._refuse(turn, "inspect_end", "", "nobody is looking around")
                    else:
                        self._end_inspect(turn, "done")
                elif command.kind == "press":
                    buttons, bad = _parse_buttons(command.detail)
                    if bad:
                        self._refuse(turn, "press", command.detail, f"not a button: {', '.join(bad)}")
                    if not buttons:
                        continue
                    if len(buttons) > 1:  # one press at a time; the rest stays first in the queue
                        self._inbox.appendleft(Command("press", " ".join(b.value for b in buttons[1:])))
                    if not self.paused:
                        self.paused = True  # taking the controls pauses the run
                        self._hold(turn, "press")
                    self._press(turn, buttons[0])
                    if len(self._burst.buttons) >= MAX_PRESSES_PER_TURN:
                        return self._end_burst(turn)
                elif command.kind == "pause":
                    self.paused = True
                elif command.kind == "resume":
                    self.paused = False
                elif command.kind == "step":
                    if self.paused:
                        self._release(turn, "step")
                        return "model"
                    print("[harness] operator: 'step' is for a paused run; it was ignored", file=sys.stderr)
                elif command.kind == "release":
                    pass  # the burst, if any, was ended above
                elif command.kind == "quit":
                    self._quit_trial(turn)
                    return "stop"
                else:
                    self._apply_operator(turn, command)
            if self.paused:
                save = self.operator.take_save()
                if save is not None:
                    if self._inspect is not None:
                        self._end_inspect(turn, "put back before a save")  # the save is of the model's game
                    self._save_waiting = save
                    if self._burst is not None:
                        return self._end_burst(turn)
                    continue
            if not self.paused:
                if self._inspect is not None:
                    self._end_inspect(turn, "put back before the model plays")
                if self._burst is not None:
                    return self._end_burst(turn)
                self._release(turn, "resume")
                return "model"
            if self.should_stop():
                if self._inspect is not None:
                    self._end_inspect(turn, "put back as the run stops")
                return self._end_burst(turn) if self._burst is not None else "stop"
            self._hold(turn, "request")
            self.sleep(PAUSE_POLL_S)

    def _quit_trial(self, turn: int) -> None:
        """The operator's ``quit``, at the boundary before ``turn``: a kept checkpoint of the game as it
        is (after ``turn - 1``), as ``save.txt`` makes one, and a ``quit`` entry in ``interventions.jsonl``
        (not an assisting kind). The caller ends the trial as ``stopped``."""
        self._quit = True
        self._inbox.clear()  # whatever else was queued is not applied: the trial is over
        self._manual_save(turn - 1, "", None)
        self.trial.log_intervention(turn - 1, "quit", "operator")
        print(f"[harness] operator quit: saved after turn {turn - 1}, stopping", file=sys.stderr)

    def _hold(self, turn: int, why: str) -> None:
        """The loop is holding before ``turn``: tell the observer, the shell and the terminal once."""
        if self._holding:
            return
        self._holding = True
        if why == "request" and self.result.turns == 0 and turn == self.result.first_turn:
            why = "start"
        if self._stepped:
            why, self._stepped = "step_done", False
        self.notify("paused", paused=True, turn=turn, why=why)
        self._op_status({"paused": True, "turn": turn, "presses": 0, "time": now_iso()})
        print(f"[harness] paused before turn {turn} (resume: Space in the watch window, "
              f"or `python -m harness operator {self.trial.path} resume`)", file=sys.stderr)
        if self.observer is not None:
            self._send_cards(turn)  # what a person pausing most often wants to look at (WP8.36)

    # ------------------------------------------- looking around (WP8.36)

    def _send_cards(self, turn: int, asked: bool = False) -> None:
        """The adapter's info cards (``inspect_cards``, optional) to the observer as ``cards``. Reads only.
        ``asked``: the operator's ``cards`` command (listed in the next record's ``extra["operator"]``)."""
        if asked:
            self._carry_ops.append({"kind": "cards"})
        if self.observer is None:
            return
        fn = getattr(self.adapter, "inspect_cards", None)
        if not callable(fn):
            self.notify("cards", turn=turn, cards=[], sandbox=False, time=now_iso(),
                        error="this game's adapter has no info cards")
            return
        try:
            cards = fn()
            json.dumps(cards)
            error = None
        except Exception as exc:  # a card never costs a turn
            cards, error = [], f"{type(exc).__name__}: {exc}"
        self.notify("cards", turn=turn, cards=cards, sandbox=self._inspect is not None, time=now_iso(), error=error)

    def _start_inspect(self, turn: int) -> None:
        """``inspect_start``: hold, and take the adapter's snapshot; presses go into a game that is put back."""
        if self._inspect is not None:
            return self._refuse(turn, "inspect_start", "", "already looking around")
        take, put = getattr(self.adapter, "snapshot", None), getattr(self.adapter, "restore", None)
        if not callable(take) or not callable(put):
            return self._refuse(turn, "inspect_start", "", "this game's adapter cannot put the game back, so looking around is not offered")
        if not self.paused:
            self.paused = True  # looking around pauses the run, as taking the controls does
        self._hold(turn, "inspect")
        try:
            snap = take()
        except Exception as exc:
            return self._refuse(turn, "inspect_start", "", f"the game could not be snapshot: {type(exc).__name__}: {exc}")
        self._inspect = _Inspect(turn, snap, now_iso())
        self.notify("inspect_start", turn=turn, time=self._inspect.started)
        self._op_status({"paused": True, "turn": turn, "presses": 0, "inspecting": True, "time": now_iso()})
        print(f"[harness] looking around before turn {turn}: the game is put back exactly when it ends", file=sys.stderr)
        return None

    def _inspect_press(self, turn: int, button: Button) -> None:
        """``inspect_press``: one press into the look-around's game. No turn record, no frames counted, nothing
        the model sees; the screen text after it goes to the observer (``inspect_press``)."""
        ins = self._inspect
        if ins is None:
            return self._refuse(turn, "inspect_press", button.value, "look around first (inspect_start)")
        if len(ins.presses) >= INSPECT_MAX_PRESSES:
            return self._refuse(turn, "inspect_press", button.value,
                                f"a look-around takes at most {INSPECT_MAX_PRESSES} presses: press Done, then look around again")
        try:
            result = self._act(turn, "inspect", [Press(button)], False)
        except Exception as exc:  # the game is put back whatever happened in it
            self._refuse(turn, "inspect_press", button.value, f"{type(exc).__name__}: {exc}")
            self._end_inspect(turn, "put back after a press failed")
            return None
        screen = mode = location = None
        try:
            obs = self.adapter.observe()  # into the look-around's game only; the restore throws it away
            screen, mode, location = obs.dialog_text, obs.mode, obs.location
        except Exception:
            pass
        entry = {"button": button.value, "executed": [b.value for b in result.executed], "stop_event": result.stop_event,
                 "feedback": result.feedback, "frames": result.frames, "seen_text": list(result.seen_text),
                 "screen": screen, "mode": mode, "location": location}
        ins.presses.append(entry)
        self.notify("inspect_press", turn=turn, n=len(ins.presses), **entry)
        self._op_status({"paused": True, "turn": turn, "presses": 0, "inspecting": True,
                         "inspect_presses": len(ins.presses), "time": now_iso()})
        return None

    def _end_inspect(self, turn: int, why: str) -> None:
        """Put the game back (``adapter.restore``) and log the look-around: one ``inspect`` entry in
        ``interventions.jsonl`` when every check matched (not assisting), else ``inspect_unrestored`` (assisting,
        also on the next record), with the presses and the checks; listed in the next record's ``extra["operator"]``."""
        ins, self._inspect = self._inspect, None
        if ins is None:
            return
        try:
            check = self.adapter.restore(ins.snapshot)
            check = json.loads(json.dumps(check, default=str))
        except Exception as exc:
            check = {"restored": False, "error": f"{type(exc).__name__}: {exc}"}
        ok = bool(isinstance(check, dict) and check.get("restored"))
        buttons = [p["button"] for p in ins.presses]
        kind = "inspect" if ok else "inspect_unrestored"
        n = len(buttons)
        detail = (f"{n} press{'es' if n != 1 else ''}" + (f": {' '.join(buttons)}" if buttons else "")
                  + ("; put back exactly" if ok else "; NOT put back exactly"))
        info = {"started": ins.started, "ended": now_iso(), "why": why, "presses": ins.presses, "check": check}
        self.trial.log_intervention(turn, kind, detail, info=info)
        self._carry_ops.append({"kind": kind, "presses": buttons, "why": why, "restored": ok, "check": check})
        if not ok:
            self._carry_intervention = Intervention("inspect_unrestored", detail)
            print(f"[harness] the look-around before turn {turn} could not be put back exactly: the trial now counts "
                  f"as assisted ({check})", file=sys.stderr)
        self.notify("inspect_end", turn=turn, restored=ok, presses=buttons, why=why, check=check)
        self._op_status({"paused": self.paused, "turn": turn, "presses": 0, "time": now_iso()})
        if self.observer is not None:
            self._send_cards(turn)  # the model's game again

    def _release(self, turn: int, why: str) -> None:
        """The loop goes on to play ``turn`` (``why``: ``resume`` or ``step``)."""
        self._stepped = why == "step"
        if not self._holding:
            return
        self._holding = False
        self.notify("paused", paused=False, turn=turn, why=why)
        self._op_status({"paused": False, "turn": turn, "stepping": why == "step", "time": now_iso()})

    _stepped = False

    def _press(self, turn: int, button: Button) -> None:
        """One press of the operator's: one ``act`` call of one press, no auto-advance."""
        if self._burst is None:
            observation = self.adapter.observe()  # the turn record's picture and facts, as for a model turn
            if self.pending is not None:
                self.pending.record.extra["reflection"] = {
                    "trigger": self.pending.trigger,
                    "skipped": ("a checkpoint was loaded before it could run" if self._loaded_this_turn
                                else "the operator took the controls before it could run"),
                }
                pending, self.pending = self.pending, None
                self._log(pending.record, pending.screenshot)
            self._burst = _Burst(turn, observation, self.frames, now_iso())
        result = self._act(turn, "operator", [Press(button)], False)
        self.frames += result.frames
        self._burst.buttons.append(button)
        self._burst.results.append(result)
        self.notify("manual_press", turn=turn, button=button.value, executed=[b.value for b in result.executed],
                    stop_event=result.stop_event, feedback=result.feedback, frames=self.frames,
                    seen_text=list(result.seen_text))
        self._op_status({"paused": True, "turn": turn, "presses": len(self._burst.buttons), "time": now_iso()})

    def _end_burst(self, turn: int) -> str:
        """Write the open burst of presses as turn ``turn`` (see ``Operator``). Returns ``"manual"``."""
        burst, self._burst = self._burst, None
        assert burst is not None and burst.results
        obs = burst.observation
        last = burst.results[-1]
        executed = tuple(b for r in burst.results for b in r.executed)
        seen = tuple(t for r in burst.results for t in r.seen_text if t)
        buttons = ", ".join(b.value for b in burst.buttons)
        ops, changes = self._carry_ops, self._carry_changes
        self._carry_ops, self._carry_changes, self._carry_intervention = [], [], None
        record = TurnRecord(
            turn=turn,
            time=burst.time,
            frame=burst.frame,
            mode=obs.mode,
            prompt="",
            reply_raw="",
            facts=obs.facts,
            intervention=Intervention("manual", buttons),
        )
        record.actions = tuple(Press(b) for b in burst.buttons)
        record.presses_requested = len(burst.buttons)
        record.executed = executed
        record.stop_event = last.stop_event
        record.feedback = last.feedback
        record.extra["manual"] = [
            {
                "button": b.value,
                "executed": [x.value for x in r.executed],
                "stop_event": r.stop_event,
                "feedback": r.feedback,
                "frames": r.frames,
                "seen_text": list(r.seen_text),
                "settle_capped": r.settle_capped,
                "act_details": r.details,
                **({"blocked_note": r.blocked_note} if r.blocked_note is not None else {}),
                **({"visit_note": r.visit_note} if r.visit_note is not None else {}),
                **({"clues": r.clues} if getattr(r, "clues", None) is not None else {}),
            }
            for b, r in zip(burst.buttons, burst.results)
        ]
        if last.blocked_note is not None:
            record.extra["blocked_note"] = last.blocked_note
        record.extra["model_calls"] = []
        if ops:
            record.extra["operator"] = ops
        if changes:
            record.extra["knowledge"] = {"changes": changes, "recall": [], "notice": None}
        record.extra["seen_text"] = list(seen)
        record.extra["act_frames"] = sum(r.frames for r in burst.results)
        record.extra["settle_capped"] = any(r.settle_capped for r in burst.results)
        record.extra["dialog_text"] = obs.dialog_text
        record.extra["location"] = obs.location
        record.extra["episode"] = obs.episode
        record.extra["explored_text"] = obs.explored_text
        record.extra["team"] = _members(obs.team)
        record.extra["opposing"] = _members(obs.opposing)
        if getattr(obs, "hud", None) is not None:
            record.extra["hud"] = _hud(obs.hud)
        self._icons_for(obs.team, obs.opposing, _hud_badges(getattr(obs, "hud", None)))
        record.milestones_new = self._note_milestones(turn)
        self._log(record, obs.screenshot)

        self.trial.log_intervention(turn, "manual", buttons)
        self.detector.intervene("manual")
        self.operator.clear_help()
        last_feedback = self._with_blocked_note(last.feedback, last.blocked_note, last)
        self.history.add(HistoryEntry(turn, tuple(record.actions), executed, last.stop_event, last_feedback,
                                      seen_text=seen, episode=obs.episode, by_operator=True))
        self.feedback = f"A human took the controls and pressed {buttons}. After the last press: {last_feedback}"
        self.seen_text = seen
        self.last_actions = None
        self.last_skipped = False

        end_team, end_opposing = obs.team, obs.opposing
        team_now = getattr(self.adapter, "team_now", None)
        if team_now is not None:
            try:
                end_team, end_opposing = team_now()
            except Exception:
                pass
        end_hud = self._hud_now(getattr(obs, "hud", None))
        self._icons_for(end_team, end_opposing, _hud_badges(end_hud))
        self.notify(
            "manual_turn", turn=turn, buttons=[b.value for b in burst.buttons], executed=[b.value for b in executed],
            stop_event=last.stop_event, feedback=last.feedback, seen_text=list(seen),
            milestones_new=list(record.milestones_new), milestones=list(self.result.milestones), frames=self.frames,
            team=_members(end_team), opposing=_members(end_opposing), hud=_hud(end_hud),
        )
        self._op_status({"paused": self.paused, "turn": turn + 1, "presses": 0, "time": now_iso()})
        for name in record.milestones_new:
            self._checkpoint(self.trial.checkpoint_path(milestone=name), turn, "milestone")
        self._judge()
        free = self._event_checkpoints(turn)
        if self.rolling_checkpoint:
            self._latest(turn)
            self.event_saves.after_latest(turn, free)
        return "manual"

    def _paused_save(self, turn: int, name: str) -> None:
        """A save asked for while paused before ``turn``: the game as it is now, after ``turn - 1``."""
        info = self._manual_save(turn - 1, name, None)
        self._carry_ops.append({"kind": "save", **info})

    def _take_carry(self, turn: int) -> tuple[Intervention | None, str | None, str | None, list[dict[str, Any]], list[dict[str, Any]]]:
        """What the operator did since the last record, for a model turn: (intervention for the record,
        hint text, operator note for the prompt, the ``extra["operator"]`` list, knowledge changes)."""
        hint = " ".join(self._hints) or None
        note = " ".join(dict.fromkeys(self._operator_notes)) or None
        intervention = self._carry_intervention
        if hint is not None:
            self.trial.log_intervention(turn, "hint", hint)  # logged when a prompt shows it
            if intervention is None or intervention.kind == "hint":
                intervention = Intervention("hint", hint)
        out = (intervention, hint, note, self._carry_ops, self._carry_changes)
        self._carried_hint_turns, self._hint_turns = self._hint_turns, None
        self._carried_hint_places, self._hint_places = self._hint_places, ()
        self._hints, self._operator_notes = [], []
        self._carry_ops, self._carry_changes, self._carry_intervention = [], [], None
        return out

    def _refuse(self, turn: int, kind: str, text: str, why: str) -> None:
        print(f"[harness] operator {kind} refused: {why}", file=sys.stderr)
        self._carry_ops.append({"kind": kind, "text": text, "refused": why})
        self.notify("operator", turn=turn, kind=kind, text=text, result=[], refused=why)

    def _snapshot(self) -> dict[str, Any] | None:
        if self.knowledge is None:
            return None
        return {"goals": list(self.knowledge.goals),
                **self._side_goals_payload(),
                **self._pinned_payload(),
                **self._set_aside_payload(),
                "entries": [{"name": e.name, "text": e.text} for e in self.knowledge.entries]}

    def _apply_operator(self, turn: int, command: Command) -> None:
        """Apply one of ``hint``, ``goals``, ``command``, ``checkpoint_load`` (or refuse an unknown file).
        Each is listed in the next record's ``extra["operator"]``; the ones that help the model are
        logged as interventions at ``turn`` (a hint when a prompt shows it)."""
        kind, text = command.kind, command.detail
        result: list[str] = []
        extra: dict[str, Any] = {}
        if kind == "hint":
            scoped, places = hint_places(text)
            hint_text, hint_turns = hint_text_and_turns(scoped)
            # Hints given before the same turn are shown as one: only where all of them may be, else everywhere.
            self._hint_places = (tuple(dict.fromkeys((*self._hint_places, *places)))
                                 if places and (self._hint_places or not self._hints) else ())
            self._hints.append(hint_text)
            if hint_turns is not None:
                self._hint_turns = max(self._hint_turns or 0, hint_turns)
            self._carry_ops.append({"kind": "hint", "text": text})
            self._carry_intervention = Intervention("hint", text)
            self.detector.intervene("hint")
            result = ["the hint goes into the next prompt"]
        elif kind == "hint_end":
            limit = self.config.prompt.hint_turns
            ended = [h.text for h in self._active_hints if h.shown < h.limit(limit)] + self._hints
            self._active_hints, self._hints, self._hints_elsewhere = [], [], []
            self._hint_turns, self._hint_places = None, ()
            self._carry_ops.append({"kind": "hint_end", "ended": ended})
            if ended:
                self.trial.log_intervention(turn, "hint_end", " | ".join(ended))
            result = [f"{len(ended)} hint{'s' if len(ended) != 1 else ''} taken off" if ended else "no hint was on show"]
        elif kind == "checkpoint_load":
            path = Path(text)
            if not path.is_file():
                return self._refuse(turn, kind, path.name, f"no checkpoint {path.name} in this trial")
            self.adapter.load_checkpoint(path)
            self.history = History.from_config(self.config)
            self._active_hints = []  # hints given before the load were about a game that is gone
            tips_dropped = len(self.tips.entries) if self.tips.changed else 0
            self.tips.reset()  # so are the operator's tips and changes: back to the config's own (WP8.29)
            extra["tips"] = self.tips.listing(None)
            self.feedback = None
            self.seen_text = ()
            self.last_actions = None
            self.last_skipped = False
            self._last_location = None  # a load is not the model's action taking it somewhere
            self._loaded_this_turn = True
            self.recap.reset_points()  # the game jumped: no bag or party change is counted across the load
            self.journeys.clear("checkpoint_load")  # the trip was in a game that is gone (WP8.47)
            self.event_saves.forget()  # latest.state and the moments waiting are of the game before the load (WP5.9)
            self._core_moments = []
            self._carry_ops.append({"kind": "checkpoint_load", "file": path.name,
                                    **({"tips_reset": tips_dropped} if tips_dropped else {})})
            self._carry_intervention = Intervention("checkpoint_load", path.name)
            self.detector.intervene("checkpoint_load")
            self.trial.log_intervention(turn, "checkpoint_load", path.name)
            result, text = [f"loaded {path.name}"], path.name
        elif kind in TIP_KINDS:
            got = self._apply_tip(turn, kind, text)
            if got is None:
                return None
            result = got
            extra["tips"] = self.tips.listing(self._last_location)
        elif kind in GOAL_LISTS:
            items = [" ".join(line.split()) for line in text.splitlines() if line.strip()]
            if self.knowledge is None:
                return self._refuse(turn, kind, text, "this run keeps no knowledge base (the knowledge_base switch is off)")
            if kind == "side_goals" and not self.config.help.side_goals:
                return self._refuse(turn, kind, text, "this run keeps no side goals (the side_goals switch is off)")
            what = {"set_aside": "goals set aside", "pinned": "pinned goals"}.get(kind, kind.replace("_", " "))
            before = self._snapshot()
            changes = GOAL_LISTS[kind](self.knowledge, items[:MAX_GOALS], turn)
            if len(items) > MAX_GOALS:
                result.append(f"only the first {MAX_GOALS} {what} were kept")
            if not changes:
                result.append(f"the {what} were already these; nothing changed")
                self._carry_ops.append({"kind": kind, "goals": items, "changed": False})
            else:
                self._carry_changes += [{**c.to_json(), "by": "operator"} for c in changes]
                now = [aside_text(x) for x in (changes[0].new or [])]
                self._carry_ops.append({"kind": kind, "goals": now, "changed": True})
                self._carry_intervention = Intervention(kind, " | ".join(now) or "(cleared)")
                self._operator_notes.append(_operator_note(kind))
                self.detector.intervene("goals")
                self.trial.log_intervention(turn, kind, self._carry_intervention.detail)
                result += [f"operator {c.line()}" for c in changes]
            extra = {"before": before, "after": self._snapshot()}
        elif kind == "command":
            line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
            run_command = getattr(self.adapter, "operator_command", None)
            if not line:
                return self._refuse(turn, kind, text, "an empty command")
            if not callable(run_command):
                return self._refuse(turn, kind, line, "this game's adapter has no operator commands")
            op: dict[str, Any] = {"kind": "command", "text": line}
            try:
                out = run_command(line)
                result = [ln for ln in str(out).splitlines() if ln.strip()] or ["done"]
                op["result"] = result
            except ValueError as exc:
                op["refused"] = str(exc)
            except Exception as exc:  # the adapter's own failure: logged, the trial goes on
                op["failed"] = f"{type(exc).__name__}: {exc}"
            self._carry_ops.append(op)
            text = line
            if "result" in op:
                self._carry_intervention = Intervention("command", line)
                self._operator_notes.append(_operator_note("command"))
                self.detector.intervene("command")
                self.trial.log_intervention(turn, "command", line)
            else:
                why = op.get("refused") or op.get("failed")
                print(f"[harness] operator command {line!r} not run: {why}", file=sys.stderr)
                self.notify("operator", turn=turn, kind=kind, text=line, result=[], refused=why)
                return None
        else:
            return self._refuse(turn, kind, text, f"not an operator command: {text}")
        self.operator.clear_help()
        self.notify("operator", turn=turn, kind=kind, text=text, result=result, refused=None, **extra)
        return None

    def _ask_for_help(self, turn, turns_since_progress, hint, intervention):
        """Level 3: checkpoint, flag the trial, tell the operator, and pause if configured. The wait
        ends with a hint (used at once) or any other operator command (applied at the next turn
        boundary, like every command; the turn goes on without a hint)."""
        self._checkpoint(self.trial.checkpoint_path(turn=turn), turn)
        self.operator.ask_for_help(turn, f"no progress for {turns_since_progress} turns")
        if not self.config.stuck.level3_pauses:
            return hint, intervention
        while hint is None and intervention is None and not self.should_stop():
            self.sleep(1.0)
            got = self.operator.poll()
            hints = [c.detail for c in got if c.kind == "hint"]
            self._inbox.extend(c for c in got if c.kind != "hint")
            if hints:
                hint = " ".join(hints)
                intervention = Intervention("hint", hint)
                self.detector.intervene("hint")
                self.trial.log_intervention(turn, "hint", hint)
                self.operator.clear_help()
            elif got:
                break
        return hint, intervention


def _parse_buttons(text: str) -> tuple[list[Button], list[str]]:
    """Button names from a ``press`` command (spaces or commas between them, any case):
    (the buttons, the words that are not buttons)."""
    buttons: list[Button] = []
    bad: list[str] = []
    for word in text.replace(",", " ").split():
        try:
            buttons.append(Button(word.upper()))
        except ValueError:
            bad.append(word)
    return buttons, bad


def _operator_note(kind: str) -> str:
    """The labelled line the model's next prompt gets for an operator change (besides a hint)."""
    return {
        "goals": "A human replaced your goals; the list under Your goals is theirs now.",
        "side_goals": "A human replaced your side goals; the list under Side goals is theirs now.",
        "pinned": "A human changed the goals under Goals set by the person running this game. Those are theirs; you cannot change them.",
        "set_aside": "A human replaced your list of goals set aside; the list under Goals you set aside is theirs now.",
        "command": "A human changed the game with a testing tool.",
    }.get(kind, "A human changed something.")


def _tip_shown(entry: TipEntry) -> dict[str, Any]:
    """One tip as ``extra["tips_shown"]`` and ``extra["tips_ended"]`` list it."""
    out: dict[str, Any] = {"id": entry.id, "text": entry.tip.text, "source": entry.tip.source}
    if entry.tip.places:
        out["places"] = list(entry.tip.places)
    if entry.tip.turns is not None:
        out["turns_left"] = entry.turns_left
    return out


def _hud(hud: Any) -> dict[str, Any] | None:
    """The adapter's ``Hud`` as plain data for the turn log and the observer: ``{"place", "badges": [{"name",
    "have", "icon_key"}], "counters": [{"label", "text"}]}``; None for none."""
    if hud is None:
        return None
    try:
        return {
            "place": str(hud.place),
            "badges": [{"name": str(b.name), "have": bool(b.have), "icon_key": b.icon_key} for b in hud.badges],
            "counters": [{"label": str(label), "text": str(text)} for label, text in hud.counters],
        }
    except (AttributeError, TypeError, ValueError):
        return None


def _hud_badges(hud: Any) -> tuple[Any, ...]:
    """The hud's badges, for ``_icons_for`` (each has an ``icon_key``)."""
    return tuple(getattr(hud, "badges", None) or ())


def _members(members: Sequence[Any]) -> list[dict[str, Any]]:
    """Team members as plain dicts for the turn log and the observer (no image data)."""
    out = []
    for m in members:
        d = asdict(m)
        d["status"] = list(d["status"])
        out.append(d)
    return out


def _call_info(response: ModelResponse, thinking: str | None = None, why: str | None = None) -> dict[str, Any]:
    """One call for ``extra["model_calls"]``: what the server said, and the thinking level asked for
    (``thinking_level``), why (``thinking_reason``: ``config`` or ``off`` without thinking on demand;
    ``notice``, ``after_invalid``, ``reflection``, ``not_needed`` with it; ``retry_after_cut``), whether
    the cap cut it and how much it thought."""
    return {
        "finish_reason": response.finish_reason,
        "thinking_source": response.thinking_source,
        "cached_tokens": response.cached_tokens,
        "cost_usd": getattr(response, "cost_usd", None),
        "server_timings": response.server_timings,
        "connection_attempts": response.attempts,
        "request_options": response.request_options,
        "model": response.model,
        "first_token_s": response.first_token_s,
        "thinking_level": response.thinking_level or thinking,
        "thinking_reason": why,
        "thinking_cut": response.thinking_cut,
        "thinking_tokens": response.thinking_tokens,
        "thinking_tokens_estimated": response.thinking_tokens_estimated,
    }


def _thinking_ran_long(response: ModelResponse, asked: str | None, *, cap: int = 0,
                       reply_cap: int | None = None) -> str | None:
    """How a call that asked for thinking ran out before answering: ``"cap"`` (the harness's
    ``model.thinking_max_tokens`` stopped it), ``"loop"`` (its thinking repeated itself and
    ``model.thinking_loop_cut`` stopped it), ``"max_tokens"`` (the server's cap ended it with
    thinking and too little reply text), or None. A call that did not ask for thinking is never
    counted: its truncation keeps the old wording.

    A truncated thinking call counts as ``"max_tokens"`` when it has no reply text, when its thinking
    came to the thinking cap ``cap`` or more, or when the server's counts say the reply itself got
    fewer than ``reply_cap`` tokens (completion minus reasoning tokens). The client cuts at the cap only
    while it can count the thinking as it streams; a hosted server (OpenRouter) sends no count until
    the end, and its thinking runs about 2.4 characters a token for Gemma 4 26B and 1.3 for Haiku 5.5
    (the Dec 3 bench), so the estimate of characters / 3.5 fell short of the cap: Gemma T2720 thought
    2,468 tokens under a cap of 2,000, left 32 for the reply, and was retried with thinking on."""
    if response.thinking_cut:
        return getattr(response, "thinking_cut_by", None) or "cap"
    if asked in (None, "off") or not response.truncated or not response.thinking:
        return None
    if not response.text.strip():
        return "max_tokens"
    thought = getattr(response, "thinking_tokens", None) or 0
    if cap and thought >= cap:
        return "max_tokens"
    done = response.completion_tokens
    if reply_cap and done is not None and thought and not getattr(response, "thinking_tokens_estimated", True) \
            and done - thought < reply_cap:
        return "max_tokens"
    return None


def _cut_info(response: ModelResponse, by: str, attempt: int) -> dict[str, Any]:
    return {
        "attempt": attempt,
        "by": by,
        "thinking_tokens": response.thinking_tokens,
        "thinking_tokens_estimated": response.thinking_tokens_estimated,
        "latency_s": response.latency_s,
    }


def _attempt(response: ModelResponse, reason: str) -> Attempt:
    return Attempt(
        raw=response.text,
        invalid_reason=reason,
        thinking=response.thinking or None,
        truncated=response.truncated,
        latency_s=response.latency_s,
        prompt_tokens=response.prompt_tokens,
        completion_tokens=response.completion_tokens,
    )


def _short_goal(text: str, limit: int = 60) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _sent_verdict(raw: object) -> object:
    """The verdict a review item sent, for the follow-up's wording (None when there was no item)."""
    return raw.get("verdict") if isinstance(raw, dict) else None


def opening_word(text: str) -> str:
    """The first word of a comment, case-folded, without punctuation ("Right," gives "right"); "" when none.
    Two comments in a row that open with the same word are flagged under ``character`` (WP8.22: the opening
    slot is where a small model's tic settles, "Right," for Haiku and "This guy" for Gemma)."""
    for word in text.split():
        bare = "".join(ch for ch in word if ch.isalnum() or ch in "'’").strip("'’")
        if bare:
            return bare.casefold()
    return ""


def _join_notices(existing: str | None, notices: Sequence[str]) -> str | None:
    parts = ([existing] if existing else []) + [n for n in notices if n]
    return " ".join(parts) or None


def _add(total: int | None, value: int | None) -> int | None:
    if value is None:
        return total
    return value if total is None else total + value
