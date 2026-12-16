"""Press execution, settling, stop events, seen text and the feedback line (WP3.4).

``Executor(bridge, profile).run(presses)`` sends a model's presses one at a time. Each press
is held ``profile.press_hold_frames`` and released ``profile.press_release_frames`` frames,
stepped one frame at a time so that every frame can be read; then the game is *settled*;
then the stop policy below decides whether the next press may go. The result carries the
presses sent, the stop event, a one-line feedback in plain words, the frames used, and the
on-screen texts that went by.

Settling
========

Step one frame at a time until the mode reader reports ``idle`` on 2 consecutive frames
(AGENTS.md: 846 probed idle frames, waits of up to 723 frames seen). Cap: 1800 frames.
The game is also settled before the first press of a turn (free when the last act ended
settled and nothing has stepped since).

Some screens never report idle (anything the mode reader reports as ``unknown``; the TM Case is read
since WP2.20, the double battle's target choice since WP2.26, the PC's Pokémon boxes since WP2.30). For
those, and only those, a *quiet* rule ends the wait early:

    the mode reader says not idle, with a detail in ``QUIET_DETAILS`` (or ``cutscene`` with
    the global script stopped and waiting on something else, status 1, which is how the
    PC's storage menu read before WP2.16), no lag, no fade, no text printing; and the *control
    signature* has been identical for ``QUIET_FRAMES`` (30) consecutive frames.

The control signature is everything a running screen keeps its progress in:
``gMain`` callbacks and its init ``state`` byte, every active task with its data (where
timers and state machines live), every text printer's active flag, state and position,
the palette fade, the global script context and its status, the field-control lock, the
multichoice delay, the start-menu/yes-no ``sMenu``, the battle script pointer and
``gBattleCommunication``, and the text the mode reader decodes. A screen that is loading,
animating a scripted step or counting down a timer changes one of these every few frames;
a screen sitting in its input handler does not. The picture is not part of it: sprite
cursors bob on screens that are waiting, so a picture rule would never fire there. Validated
by probing each kind of quiet point met in scripted play and in the random hunt (WP3.4: the
Mart, the Pokémon Center's choice box, the naming screen and the Pokédex, all read properly
since WP2.4b; the PC's storage menu, read since WP2.16; now the box menu of the PC's
Pokémon boxes): a 12-frame press there takes effect, and 600
further frames with no input change neither the signature nor the mode reader's answer
(tests/test_actions.py, tests/fixtures/actions/hunt.py). Where a cosmetic task keeps a timer
in its data the rule never fires and the cap applies. A cap hit sets
``ActResult.settle_capped``, is listed in ``details['cap_hits']`` and is said in the feedback
line; it is never a stop event.

Stop policy
===========

After each press the settled state is compared with the settled state before it. Screens
are sorted into kinds (``kind()``): FIELD (overworld), TEXT (a box waiting for A/B),
QUESTION (yes/no, multichoice, battle yes/no, save prompt, the bag's item submenu), MENU
(cursor menus and screens: the start, party, bag, option and battle menus, the summary, the
Mart's list, a quantity box, the naming screen, the move to forget, the Pokédex) and SCREEN
(anything the reader cannot read or that did not settle). A screen waiting for A or B to move
on (a message box, the level-up box, a Pokédex page after a catch) is TEXT. If any message box was
printed while the press settled, the "before" kind counts as TEXT: a battle turn or a
reply was shown in between. Rows are checked in order; the first that matches decides.

==  ==========================================  ==============  =========================================
#   Transition                                  Result          Why
==  ==========================================  ==============  =========================================
1   map changed                                 map_changed     A new place; the model should look before
                                                                acting there (spec).
2   coarse mode changed (battle / overworld /   mode_changed    A battle started or ended, a dialog or
    other)                                                      menu opened, or control came back (spec).
                                                                Covers: a wild battle mid-walk, a sign
                                                                walked into, the start menu opening with
                                                                its remembered cursor, a dialog closing
                                                                (the next A would talk again).
3   FIELD -> FIELD, direction press, tile       blocked         Wall, furniture or a person (spec). A
    unchanged                                                   12-frame press turns *and* steps, so a
                                                                turn alone is a block too. The rest of
                                                                that move is dropped; when the next
                                                                requested press is not a direction (A
                                                                on the person bumped into), the
                                                                sequence goes on from there instead.
4   FIELD -> FIELD otherwise                    continue        Walking (a ledge moves two tiles).
5   QUESTION -> QUESTION, same message          continue        Cursor moving between YES and NO.
6   anything else -> QUESTION                   dialog_changed  A queued A must never answer a question
                                                                the model has not seen (also the bag's
                                                                USE/GIVE/TOSS submenu, the Mart's price
                                                                question, "Use next POKéMON?").
7   TEXT -> TEXT                                continue        Pages of a dialog, chained boxes of a
                                                                scene, battle messages: what A/B is for.
                                                                Passed pages go to ``seen_text``.
8   TEXT -> MENU or SCREEN                      dialog_changed  An A meant to advance text would choose
                                                                in a menu that just appeared (the battle
                                                                action menu after a turn, a shop list).
9   QUESTION -> TEXT                            continue        The answer's reply; the model chose it.
10  QUESTION -> MENU or SCREEN                  dialog_changed  A new screen came from the answer.
11  MENU -> MENU, same detail                   continue        Cursor movement, option values, summary
                                                                pages, letters typed on the naming
                                                                screen, a quantity changed.
12  MENU -> other MENU by B; also the bag's     continue        Backing out is predictable and B never
    item submenu -> the bag by B                                confirms (the item submenu's B is its
                                                                CANCEL).
13  battle action menu -> move menu (FIGHT)     continue        Choosing FIGHT then a move is one choice.
14  MENU -> other MENU otherwise                dialog_changed  A submenu or new list opened; its cursor
                                                                and entries are not known in advance
                                                                (the Mart's list -> its quantity box).
15  MENU -> TEXT                                continue        The game answers the choice in a box.
16  MENU -> SCREEN                              dialog_changed  A screen the harness cannot read opened.
17  SCREEN -> SCREEN, not A, or A that opened   continue        Cursor moves on an unreadable screen.
    or closed nothing
18  SCREEN -> SCREEN after an A that opened or  dialog_changed  A confirmed something nobody can read
    closed something (main callbacks or the                     (a PC box, a storage menu); the model
    set of running task functions changed)                      must look.
19  SCREEN -> anything else                     dialog_changed  Left the unreadable screen; look first.
==  ==========================================  ==============  =========================================

``dialog_changed`` is the spec's "the dialog text changed", widened to "the screen now
presents something new to choose from". Stop events are always on: they are harness
behaviour, not a help switch. ``decide`` is the same for every press; the one place its stop is not
final is a choose followed by another choose, which goes on past rows 6, 10 and 14 onto a menu the
reader lists, never onto a yes/no question (see "A chain of chooses").

Seen text
=========

Every frame of a press and its settle is sampled. Message-box text (not menu listings) is
collected as completed boxes: a box is complete when a new box starts that does not extend
it. A box that scrolls up a line (0xFA: its top line goes out of sight and the text goes on
below) is the same box, kept whole with the lines that went out of sight (up to
``MAX_SEEN_CHARS``; beyond that a new entry starts), so it is listed once (WP2.14: the nurse's
"Thank you for waiting. / We've restored your POKéMON to / full health." was two entries). The
box on screen before the act and the one on screen after it are left out (the model sees those
in its observations): of a box that was on screen before and scrolled on, only the lines from
the last one already on screen; of a box still on screen at the end, only the lines that
scrolled out of sight. A message above a menu's entries at the end (the Mart's quantity box)
counts as on screen. In order, the last ``MAX_SEEN_TEXTS``
(``AUTO_MAX_SEEN_TEXTS`` with auto-advance on; a drop is counted in
``details['seen_text_dropped']``).

Repeated boxes (WP7.59, the user's decision of Dec 7, 2026: stop hiding repeated messages). A box whose
text equals an earlier one is kept when another box came between the two: "WARTORTLE used WATER GUN!",
"It's not very effective…", "Foe STARMIE used WATER PULSE!", "It's not very effective…" are four texts
(until then the second verdict was dropped, so the foe's move read as one with no effect message). A box
read again with nothing between (the same text the moment before, or the box on screen before the act)
stays one text. Of the box on screen at the end only its last occurrence is left out: an earlier,
separate occurrence of the same text stays in the list. ``on_text_box`` follows the same rule.

Occurrences (WP8.52, stage 0 of the battle evidence feed). Beside the seen texts the log keeps every
completed box of the act in order, whatever became of it (``TextLog.occ``; ``Executor.last_occurrences``
after an act): the box on screen before the act (``start``), each box kept (``kept``), a box read again with
nothing between (``again``), and the box new in the act still on screen at its end (``end``). Each has its
ordinal, frame (counted from the act's start), coarse mode, mode detail and whole text (never cut), and ``delivered``: its index in
``seen_text``, ``dialog`` (on screen at the end: the next prompt's Dialog), ``start_boundary`` (already in
the previous prompt), ``dedup`` or ``dropped_limit``. Recording them changes nothing in ``seen_text``, the
feedback or the frames (``harness.gen3.transcript`` reads them).

Auto-advancing text (WP7.1)
===========================

``run(presses, auto_advance_text=True)`` (the adapter's ``act`` keyword, set by the core
from a help switch; this module never sees the config): after the model's presses have
ended (run out, or cut by a stop event; also when there were none), the executor itself
presses A while the settled screen is *plain text*, and stops at the first screen that is
not. ``auto_stop()`` decides, after every settle:

- plain text, pressed: the mode reader reports idle and ``waiting_for == advance_text``
  (``kind()`` TEXT), with any detail but ``unknown``. Met in the emulator: ``dialog`` (field
  dialogs and signs, scene text, the nurse's and Mart's replies, the white-out text and the
  speech after it), ``battle_message`` (a battle message with the down arrow), and
  ``battle_level_up`` (both pages of the level-up box), ``pokedex`` (the page a newly caught
  species gets). The same rule covers a message waiting on a menu screen (the bag's "Threw
  away" reads as ``dialog``); A only closes those too.
- ``unread``: plain text whose text the reader cannot decode (``text`` None). Not pressed:
  paging it would lose it, since the model would see it only in the picture. ("It won't have
  any effect." on the party menu, printer 6, was one until WP2.14; it is now read from ROM and
  is a ``dialog``.)
- ``free``: the player can move (mode overworld). Never press A there: it would talk again.
- ``question``: yes/no, multichoice, battle yes/no, the save prompt, the bag's submenu.
- ``menu``: every menu and list (start, party, bag, option, summary, battle action and move
  menus, the shop list, quantity box, naming screen, move to forget, the Pokédex lists).
- ``screen``: ``unknown``, or anything else not idle on plain text.
- ``quiet`` / ``cap``: the screen settled by the quiet rule or ran to the settle cap.
- ``unreadable``: the facts still advised a re-read (lag) after their retries.
- ``sign_again``: a sign's text that came back in the same act on a slope of Cycling Road, where the
  bicycle rolls into the sign below it again each time its text closes (WP7.82).
- ``limit``: ``AUTO_CAP`` (80) auto presses in one act. The longest run met is Oak's
  Pokédex scene: 32 presses, 35 texts; Oak's walk-up and lab speech is 15.

A dialog followed at once by another (a scene), a battle starting or ending, and a warp in
between all carry on: each auto press settles like a model press (idle, quiet rule, cap),
and only the settled screen is judged. Every frame is sampled into the same ``TextLog``, so
the box open when the model's presses ended goes into ``seen_text`` once A moves past it
(the screen auto-advance stops at does not: the next observation shows it).

``executed``, ``requested`` and ``stop_event`` describe the model's presses only. Auto
presses are counted in ``details['auto_advance']`` (``presses``, ``boxes``: texts they added
to ``seen_text``, ``ended``: the reason above, ``detail``: the screen it stopped at, ``on``:
the detail each press was made on); ``frames``, ``settle_capped``, ``details['settles']``
and ``details['cap_hits']`` (marked ``auto``) include them, and the adapter feeds every
auto press's reading to the milestone tracker. With the flag off nothing of this runs and
``details`` has no ``auto_advance`` key.

Text paged before an item (WP7.49). With the flag on, when the next item of the act is a walk_to,
go_to, explore, choose or type and the settled screen is plain text (``auto_stop`` None), that text is
paged first, by the same presses auto-advance makes at the end, and the item then runs on the screen it
leads to: a won battle's messages before a walk (Qwen 4 35B, Dec 5, 2026, T2047: "could not walk to
(18,37) because a battle is on", then "along the way the battle ended: you won"; 23 such turns),
"Please come again!" after SEE YA!, "WARTORTLE is already in battle!" after SHIFT before the next choose.
The item still fails when the paging stops somewhere it cannot run (a question, a menu, the battle going
on). The paging is a ``PagedRun`` in the timeline, told where it happened: "..., then chose TACKLE and
battle text appeared, then the text was advanced for you (4 boxes) and the battle ended: you won, then
walked 17 of 46 steps toward (18,37)" (and "and now a question is waiting" when it stopped at one). Its
box count is the texts of ``seen_text`` listed by then, and the end-of-act sentence counts only those
after it; its presses are in ``details['paged_before']`` (``item``, ``presses``, ``boxes``, ``ended``,
``detail``, ``on``), its readings count for the act's changes, the battle Pokémon list's message and the
way back. Buttons do not page: A, B and the rest do what they did before. The exception (item 112): a direction
press after a choose of the same act. In ["YES", DOWN, walk_to, RIGHT x5] at a boulder the DOWN was spent on "VENUSAUR
used STRENGTH!" and the rest ran as if the player had stepped (LUNA T53060; 16 of 1,171 turns lost presses so); now the
text is paged and the press then moves the player. Paging that ends anywhere but free in the field ends the act there.

The feedback line gets one more sentence, e.g. "The text was advanced for you (3 boxes);
along the way the battle ended: you won, and you can move again." (endings: "you can move
again", "now a question is waiting", "now <the menu> is open", "the text is still going",
...). The number of boxes is the number of texts in ``seen_text`` (``details['auto_advance']
['listed']``), so that the count and the list the model is shown agree (the auto presses'
own count is ``boxes``). Money, bag, party and level changes cover the whole act, auto presses
included. When the act showed "It won't have any effect." and the bag holds as many of the item the bag
worked on (``gSpecialVar_ItemId`` at the act's settles) as before, the line ends "Antidote was not used:
it is still in your bag (x1)." (WP7.39, ``_no_effect_sentence``). From WP7.41: a status condition a
party member had at the start and not at the end is told from RAM ("Wartortle's paralysis was cured.",
"Wartortle woke up.", ``_status_sentences``); in a switch the Pokémon sent out (and the one called back)
get their HP change from their party entries ("Your Magikarp HP 17→10/17.", ``_switched_hp``); a message
the battle's Pokémon list printed and auto-advance closed back to the list is quoted ('The game said:
"WARTORTLE is already in battle!"', ``_menu_message_sentence``); a ball that did not hold ends "The wild
Zubat broke free." (``_ball_sentence``, from the game's four texts for it in ``seen_text``).

Text boxes as they go by (WP8.8)
===============================

``Executor.on_text_box`` (None by default; the adapter's ``on_text_box``) is a plain callback for
someone watching. With None nothing below runs. Otherwise it is called with a dict, in the order
the game shows the boxes, at three moments:

- ``advance`` True: a message box has finished printing, waits for A or B (``idle`` and
  ``waiting_for == advance_text``, the same test as auto-advance's plain text, menu messages
  included), and A or B is about to be pressed on it, by the model (``auto`` False) or by
  auto-advance (``auto`` True). The callback runs before the press goes out, so a watcher may hold
  the picture there. A walk's presses are directions and never call it.
- ``advance`` False, a box that went by: a box the text log completed that was not reported
  already (battle messages that advance by themselves, a box passed while settling).
- ``advance`` False, the screen the act ends on: its message (a box waiting for A or B, or the
  question of a yes/no or multichoice box without its choices). It is not reported again when the
  next act presses A or B on it (the watcher had the model's thinking time to read it).

Each dict has ``text`` (the whole box), ``mode`` (the coarse mode it was shown in), ``new`` (True
when it starts a new conversation: the first box since the player was free, or since the coarse
mode changed), ``advance``, ``auto`` and ``button`` (``A``/``B`` for ``advance``, else None). A box
is reported once per occurrence: the same text again after another box is reported again, as the text
log keeps it again (WP7.59). Nothing here reads or steps the emulator beyond what the act does
anyway, so a run with the callback set is frame for frame the run without it; an exception the
callback raises is swallowed.

Walking (WP7.6, the ``pathfinder`` switch)
=========================================

A ``WalkTo`` item among the presses (the core passes one only with the switch on) counts as
one press toward the limit. ``_walk`` runs it:

- The player must be free: the settled reading is the overworld. Otherwise nothing is pressed
  and the walk fails (``not_free``).
- ``pathfind.read_terrain`` reads the whole current map, ``pathfind.plan`` finds the way (see
  that module for what the target means and what is avoided). A target outside the map fails
  (``off_map``), one with no way to it fails (``no_way``).
- In a dark place (WP7.62: ``tilemap.flash_level`` not 0) the walks keep to the tiles the exploration memory
  has seen (``Executor._terrain``): a target never seen fails at once (``dark``: "(40,15) has not been seen:
  it is dark here, and a walk goes only over ground you have seen"), a way around a blocked run is refused
  when its end was not seen (refusal ``dark``), and a "no way" answer says "over ground you have seen".
- The way is pressed one direction at a time, each press held and settled like a model press
  and judged by the same stop policy, so a battle, a dialog, a scene or a map change ends the
  walk and the sequence (that stop event). Before each press the people are read again; if
  someone now stands in the next tile, or a press did not end where planned (a bump into
  someone who moved, a level other than planned), the way is planned again from there, at
  most ``pathfind.MAX_REPLANS`` times; after that the walk ends ``blocked``. A walk ends
  after ``pathfind.MAX_WALK_STEPS`` steps (``cap``).
- ``beside`` and ``across`` walks end with one press toward the target when the player does
  not face it already: a turn (the game counts it as a bump). If the target tile has become
  free by then, the way is planned again and the walk steps onto it. A sign that opens when
  faced ends the walk with its dialog (``mode_changed``). When the target was someone who has
  stepped off it (WP2.17; a person in mid-step still holds the tile left, so a plan onto it found
  no way and the walk ended ``no_way`` on its own stand tile, skipping the A after it: L T21, T79,
  T106), the walk follows them (``WalkRun.moved``): "Walked 3 steps to (1,4), next to (2,4) (the one
  you walked to moved there from (2,5)), facing right." Within the replans it cannot follow, it
  ends ``arrived`` where it is ("; the one you walked to has moved on to (2,3)"); when they are no
  longer on the map, ``gone`` (``walk_failed``).
- A replan that finds no way says why, as a walk that found none from the start does ("then no
  way on was found from (14,69): what stands at (15,69) is in the way"). Cut trees, Rock Smash
  rocks and boulders off the screen (``pathfind.Body.fixed``) are kept off by every plan.
- A ``warp`` walk ends with the press into the door, stairs or mat: the map changes. A warp pad whose
  destination is the same map (Silph Co., the Saffron City Gym: ``parts.same_map_warps``) moves the player
  with no change of map; the walk ends there as arrived, with no stop event: "Walked 22 steps and stepped onto
  (29,14), which moved you to (32,20) in this same place." (``WalkRun.pads``; a direction press onto one says
  the same, ``PressRecord.pad``). Before WP7.64 the walk planned again from where the pad put it and went round
  to the cap. A go_to over such a pad (a link between two parts of one map) goes on as through any exit.
- Surf (WP7.64). A plan made while surfing keeps to the water it is on: a step onto land (level 3) ends
  surfing, and the planner does not take water again from there. When no plan is found and the party can Surf
  (``surf_usable``: the Soul Badge and a member that knows SURF), the walk goes to the shore where a way with Surf
  meets the water (``pathfind.surf_route``), turns to face the water and ends ``surf`` (``WalkRun.surf``: the
  water tile), and the feedback adds ``SURF_HINT``: "Walked 25 steps to (77,6), where the way toward Route 19 goes
  on over the water at (78,6). ... To go on over the water, face it and press A to Surf.". A go_to whose first
  exit no plan reaches does the same. A press into water on foot adds "You face it now: press A to Surf." to
  its note when Surf can be used.

The walk's presses are records (``PressRecord.walk``) like any other: they feed the milestone
tracker, the exploration memory, the money/bag/party changes of the feedback and the settle
details. The model is never told the way: ``executed`` lists the walk once, as the
``WalkTo``, never its presses, and the feedback has one phrase per walk.

When the sequence goes on: a walk that arrived lets the next item run. A walk that failed or
was cut ends the sequence with its stop event (``walk_failed`` for ``not_free``, ``off_map``,
``no_way``, ``cap`` and a turn that stepped off (``moved_off``); ``blocked``; or the event that
stopped it), and as with presses there is no stop event when nothing was left to run. A walk
counts as a move for the blocked rule: after a blocked direction press, a walk that follows is
dropped like a direction, while an A between the two still runs and the walk after it too.

The phrases (``_walk_phrase``), each starting the feedback line when the walk comes first:
"Walked 14 steps to (36,20)." / "Walked 9 steps to (33,11), next to (34,11), facing right." /
"You are at (4,3), across the counter from (2,3), facing left." / "You are already at (6,8) in
Pallet Town." (WP7.21: with the place, the facts' location label) /
"Walked 17 steps to the door at (16,13) and went through it into <place>." (a warp: door,
entrance or exit; WP2.17, before it "..., then entered <place>.", which read as news) / "Walked 6 of 14 steps toward
(36,20), then a battle started (wild Pidgey Lv 2)." / "Walked 3 of 9 steps toward (3,4), then
the way on from (5,6), where you stopped, was blocked." (WP7.39: before, "then blocked at (5,6)",
which named the player's tile as if it were the block) / "No way to (36,5) was found from here." / "(60,3) is not in this place,
which goes from (0,0) to (39,39)." (WP7.12: with the size of the place, and what the exploration
memory holds at that tile in another place: "(16,13) is not in this place, which goes from (0,0)
to (12,13). In Pallet Town, (16,13) is a door that leads here.") /
"Could not walk to (5,8) because text is on the screen." (or a battle is on, a question is
waiting for an answer, a menu is open, the game is busy) / "Walked 64 of 80 steps toward
(30,2); one walk goes at most 64 steps." A walk counts steps as a run of direction presses does
(WP2.13, WP7.11): every press that moved the player, and the press over a map's edge, but not the
press through a door, stairs or an exit mat, which is used rather than walked ("Walked 8 steps to
(7,10), then entered Route 2." for eight tiles and the mat; before WP7.11 it said 9; "Went through
(7,10), then entered Route 2." when that press was the only one). A step that leaves the player
facing a sign the game opens (north or south of it) is told as such, not as walking into it:
"Walked 46 of 59 steps toward X, then a step down brought you face to face with the sign at (39,59),
and the game opened it." (before WP7.42 "a step left you facing the sign", which read as a step to
the left; the planner avoids such steps where a walk of the same length does not need them:
``pathfind``). A walk_to, or a go_to inside one place, stopped on the way by a battle or by a trainer
who saw the player ends with "The walk was cut short by a battle: once it is over, send the same
walk_to again to go on." (WP7.42; never after a place's own message, which would stop it again). A walk_to
whose last step put the player on its tile as the battle started (an exit mat, before the press through it) is
"Walked 6 steps to (11,20), then a battle started ...", with no such sentence (WP7.95, ``_on_target``).
``details['walks']`` holds, per walk, the target,
start, kind, how it ended, the stop event, steps made and planned, replans, every plan as
direction letters, where it ended and facing which way: for the log only.

The same answer again (WP7.39). A walk_to or go_to that pressed nothing and failed (``no_way``,
``off_map``, a refused go_to) is counted on the map it was sent on, by the item as sent
(``Explorer.walk_answer``, kept in the exploration memory and its sidecar): when its phrase is the one
the same item got the last time or times there, in a row, the feedback adds "The same answer as the last
3 times you sent {"walk_to": [25, 21]} here." A walk of that item that pressed something or got there
forgets the count. In the 12B game of Dec 2 to 3, 2026 "No way to (25,21) was found from here ..." came
18 times in T2609 to 3028, from tiles across one pocket, with nothing saying it was the same.

Going to a place (WP7.8, the ``pathfinder`` switch)
==================================================

A ``GoTo`` item (``{"go_to": "name"}``) counts as one press too. ``_go`` runs it:

- ``Executor.places`` (a ``places.PlaceGuide`` over the adapter's exploration memory) says what
  the name means (``places.py``: an exact name, else a unique part of one, without regard to
  case or accents) and which exits of the current map lead toward it over exits the player has
  been through. Nothing is pressed when the player is not free (``not_free``, as a walk), when
  the name is not a place the player has been (``unknown``: the feedback lists up to twenty names
  that would work, nearest first, then how many more, and the signs read whose text holds the name,
  with their place and tile; WP8.19), could mean several (``ambiguous``: it lists them), or no way
  to it is known (``no_route``); these end ``refused`` with ``walk_failed``. Already there: no
  press, no stop event, the next item runs.
- Otherwise the whole map is read once and, among the links with the fewest exits still to go,
  the exit tile the player can reach in the fewest steps is chosen (an edge tile must be one to
  stand on, any other exit one to go through). None reachable (a one-way ledge in the way):
  ``no_way`` with ``walk_failed`` and nothing pressed. The walk to it is ``_walk`` exactly as for
  a ``walk_to`` of that tile, under every stop event and the 64-step cap; for a map edge one more
  press in the edge's direction crosses it.
- Going through the exit ends the act with ``map_changed``. When the map entered is the place
  the act ends there (no stop event if nothing was left to run); otherwise the feedback names the
  next place on the way and says to send the same go_to again. A go_to never goes through two
  exits in one act.
- Unlike a ``walk_to``, a go_to that did not get to the place sets its stop event even as the
  last item (``map_changed`` after one exit of several, ``walk_failed``, ``blocked``, or the
  event that stopped it), so the log says it is not finished.

``executed`` lists the go_to once, as the ``GoTo``. ``details['walks']`` holds it like a walk,
with ``go_to``, ``outcome``, ``goal``, ``exit``, ``toward``, ``entered``, ``reached``, ``next``
and, for a refusal, ``names`` (with ``more`` and ``signs`` when there are any). Phrases
(``_go_phrase``): "Walked 9 steps and entered Viridian
City - Pokémon Center 1F." / "Walked 23 steps and entered Route 2. On the way to Viridian City -
Pokémon Center 1F: next through Viridian City. Send the same go_to again to go on." / "Walked 6 of
40 steps toward Route 2 on the way to Viridian Forest, then a battle started (wild Pidgey Lv 3)." /
"No way was found from here to the south edge at x=7..10, toward Viridian City." / '"Cerulean"
is not a place you have been to; places you can go to: Mart, School, ..., and 3 more.' / '"OAK
POKÉMON RESEARCH LAB" is not a place you have been to; places you can go to: Mart, ..., Professor
Oak's Lab. A sign you read in Pallet Town, at (16,16), says "OAK POKéMON RESEARCH LAB".' / '"Route" could mean
Route 1, Route 2 or Route 22; send one of these names' / "You are already in Viridian City." /
"Walked 64 of 80 steps toward ...; one walk goes at most 64 steps, so send the same go_to again to
go on."

Exploring (WP7.33, the ``explore_action`` switch)
================================================

An ``Explore`` item (``{"explore": true}``) counts as one press. ``run(..., explore=True)`` means the core
offers it on this turn; ``_explore`` runs it:

- Not offered (``explore`` not True), or an explore earlier in the same act already walked: nothing is
  pressed and the act ends with ``explore_unavailable``, also as the last item ("explore pressed nothing:
  it is not offered on this turn" / "...: it walks only once, and it already did in this action"). The
  core adds when it is offered; this module knows nothing of notices.
- The player must be free, as for a walk (``not_free``, ``walk_failed``).
- ``Executor.explore_target`` (set by the adapter) gives the exploration target as the target line of
  the last observation names it (``explore.Target``: the same line when the player has not moved since,
  else the target finder's answer from here). None: "explore found nothing left to explore that can be
  walked to from here, so nothing was pressed" (``no_target``, ``walk_failed``, also as the last item).
- The walk to the target's tile is ``_walk`` exactly as for a ``walk_to`` (stop events, replans, the
  64-step cap, stops and people off the screen avoided). For a way out (``exit``) and the exit toward
  another place (``elsewhere``) the tile is the one the exit is used from: once there, one press in the
  target's direction goes through it (an edge is crossed and counted as a step, a door, stairs or mat is
  gone through), so an explore goes through at most one exit. A walk that went through by itself (onto a
  warp) is not pressed again.
- As a ``walk_to``, a walk that arrived lets the next item run; one ended by an event ends the sequence
  (with the event only when items are left). ``ActResult.explore`` is ``ExploreRun.summary()`` of the
  first explore of the act: ``used`` is true when it pressed anything, which closes the core's offer.

``executed`` lists the explore once, as the ``Explore``; ``details['walks']`` holds it like a walk with
``explore``, ``target_text``, ``target_kind``, ``press`` and ``entered``. Phrases (``_explore_phrase``):
'Explored toward "Ground you have not walked: (10,10), 6 steps from here (east of you)": walked 6 steps to
(10,10).' / 'Explored toward "A way out of here you have not used: the north edge at x=12..13, 4 steps
from here to (12,0) (north of you), then UP crosses it": walked 4 steps to (12,0), then crossed into
Route 1.' / '... : walked 5 steps to (6,12), then went through it into Pallet Town.'

Testing a claim (WP8.43, the ``claim_test`` switch)
==================================================

A ``ClaimTest`` item (``{"test": 1}``) counts as one press. ``run(..., claim_test=TARGET)`` means the core has
an offer open, and TARGET is the adapter's own data for it (``claimtest.offer``). ``_claim_test`` runs it:

- No offer open (``claim_test`` false), or a test earlier in the same act already walked: nothing is pressed
  and the act ends with ``test_unavailable``, also as the last item ("test pressed nothing: no test is
  offered on this turn"). The core adds why.
- The player must be free, as for a walk (``not_free``, ``walk_failed``).
- Then, leg by leg: ``Executor.claim_test_step`` (set by the adapter: ``claimtest.step``) says either which
  links of this map start the shortest way the player has used toward the target's place (``hop``: the exit
  tile is chosen as a go_to chooses it, walked to, and gone through, an edge crossed with one press), or the
  tile to walk to in that place (``final``: for an exit, the tile it is used from; the test never goes
  through it: for an exit mat or side stairs, whose tile is the one it is used from, the plan's last press,
  the one that warps, is left out, WP8.49), or that it is already examined (``seen``) or out of reach (``no_way``). At most
  ``MAX_TEST_EXITS`` exits. Each leg is a ``_TestLeg`` walk under the usual stop events (a battle, a dialog,
  a scripted stop, a new screen), listed in ``details['walks']``; an exit that leads into a scene stops it.
- ``ActResult.claim_test`` is ``ClaimTestRun.summary()``: ``used``, ``outcome``, and ``verdict``, what the
  walk showed in words the core puts after "Tested on turn N: " ("you reached the west side of Mt. Moon - 1F and
  saw new ground there.", "the walk was stopped by a battle before reaching it.", "...; nothing new was on
  screen there."), judged by the tiles of the target's map the memory has seen before and after. As a
  go_to, a test that did not get there ends the sequence with its event even when it was the last item.

Phrase: 'Walked toward the west side of Mt. Moon - 1F to test your claim: walked 9 steps and went through the
door (18,5) into Mt. Moon - 1F, then walked 14 steps to (4,20).'

Walking around (WP7.10, the ``walk_around`` switch)
==================================================

``run(..., walk_around=WalkAround(...))`` (the core passes it only with the switch on). When the
model's actions begin with a run of direction presses (every item up to the first that is not a
direction press) and a press of that run is blocked, ``_detour`` decides, from the planner's rules
only:

- The blocked press is the run's last: no detour (``last_press``). Pressing into a door, a sign, a
  person or a counter at the end of a run is how the model uses them, so that stays as it was.
- The player is not free, or on another map than where the act began: no detour.
- The blocked press faced a counter (``counter``, WP7.36): facing one is how the model talks across
  it, so no detour and nothing said (the blocked note says "talk across it"). In the Gemma 4 12B run
  of Dec 2, 2026 (turn 729) UP x3 then A at a Pokémon Center's counter talked to the nurse, and the
  feedback added "You were not walked around it: someone or something stands on (7,2), ...".
- Where the whole run would have ended had nothing been in the way (``pathfind.straight_run`` from
  the tile the act began on: one tile a press, two over a ledge that faces the press). Off the map
  (``leaves_map``), or a tile that cannot be stood on (``end_not_standable``: a wall, water, a sign,
  a door, someone standing there): no detour.
- The way there from where the player stands (``pathfind.plan_around``): like every plan it never
  leaves the map and never walks into a warp (door, stairs, mat press) on the way, and it jumps a
  ledge only from a tile the straight run would have jumped it from, so it never takes a one-way
  step the model did not ask for. None (``no_way``), or longer than ``WalkAround.cap(presses of the
  run)`` steps (``cap``; also the walk's own cap): no detour.

A refused detour changes nothing in the game: the act goes on exactly as without the switch (the
press stays blocked, the blocked note is set). For ``end_not_standable``, ``leaves_map``, ``no_way``
and ``cap`` (``TOLD_REFUSALS``) one sentence is added at the end of the feedback (WP7.11; the prompt
promises a walk around "if you can stand there", and a silent refusal left the model sending the
same overshoot): "You were not walked around it: (21,39), where these presses would have ended had
nothing been in the way, cannot be stood on." / "...: an item ball is on (35,5), where these presses
would have ended had nothing been in the way." (what stands there, ``tilemap.on_tile_words``: an
object, a person (youngster), a Pokémon; "someone or something" when it cannot be read) /
"...: (x,y), where ... had nothing been in the way, is a door, and a way around never goes through
one." / "...: had nothing been in the way, these presses would have ended past the edge of this place,
and a way around stays in it." / "...: no way to (x,y), where ..., was found from here." / "...: the
only way to (10,9), where ..., jumps a ledge these presses would not have jumped." (WP7.39: "had
nothing been in the way" since a 12B read the tile as where its presses had ended when the first was
blocked, T1358; the object named since it took an item ball for a person, T3521) / "...: the
way around to (28,19) is 16 steps, too long for these presses (at most 12); {"walk_to": [28, 19]}
walks it." (the walk_to part since WP7.23: a way exists, and walk_to is in the reply format whenever
``walk_around`` is on). Never for
``last_press`` (pressing into something on purpose). Otherwise the way is walked by ``_walk`` under every stop event;
``executed`` gets ``WalkTo(end)`` after the blocked press (the harness walked it; the model asked
for presses), and when it arrives the rest of the model's actions run as if the run had completed.
A way around that did not arrive (a battle, someone in the way) ends the act with its event.
``details['detours']`` holds every detour considered, with ``refusal`` (None when walked), the
blocked press, where, the end tile, the way's length and the cap, and the walk fields. The phrase:
"..., then you were walked around it to (28,19) in 16 steps" / "..., then you were walked around it
toward (8,35): 3 of 7 steps, then a battle started (wild Pidgey Lv 2)". ``blocked_note`` keeps the
note of the press that was blocked; the core adds it to the feedback under its own switches.

WP7.69 (the Luna games of Dec 9 to 10, 2026): a press blocked by a boulder (``OBJ_EVENT_GFX_PUSHABLE_BOULDER``,
with Strength in use or not) is never walked around (refusal ``boulder``, not told): it is a try to push it, and
"walked around it to (12,17)" was taken for where the boulder went (T22249, T23146). Its note says why it stayed:
"... Strength is on, but it cannot be pushed right from here, because (13,19) past it is not free." (the text map's)
or "A boulder is in the way at (7,18): Strength is not in use here, so pressing into it does not move it. Face it
and press A to check it." (``FLAG_SYS_USE_STRENGTH`` clear; the game clears it on every map load). Every way
around keeps off the tile the blocked press failed to enter (``WalkRun.closed``; refusal ``end_blocked``, not told,
when the run would end on it), and any walk whose step stays put with the press taken and nobody there closes that
tile for its replans (``_unexplained_block``): on Route 21 a surfer's way around planned DDD through a fisherman's
shore tile five times. A way around that took no step reads "..., then a way around it toward (11,10) was tried,
but its first step was blocked too, so you are still at (11,7)", never "you were walked around it". The notes a
surfer gets: "A person (fisherman) stands on (11,8), at the edge of the water: you cannot get out of the water onto a
tile where someone stands." and "A waterfall is at (11,25): you moved onto it and its current pushed you back."
Since WP7.72 these notes are the text map's (``tilemap.blocked_note``, ``facing_note``), which also draws the person
on the shore as in the way and the waterfall with its own mark, so "Next to you" no longer calls either "open".

A sign read again (WP7.22). In the Gemma 4 26B-A4B run of Nov 30, 2026 the model, at (16,17) in Pallet
Town, sent UP x4 toward the lab door twelve times (turns 168 to 179), and each time the first press
walked into the sign at (16,16) and read it, without moving: a dialog, not a block, so no way around
was considered. Now, with ``walk_around`` and ``auto_advance_text`` both on, a press of the leading
run (not its last) that walks into a sign without moving is treated as a block when the memory had
counted a reading of that sign before the act (``MapMemory.sign_reads``; a first reading stays a
plain reading): the sign's text is closed then and there by the same auto-advance presses that would
have closed it at the end of the act (they are listed with the act's auto presses), and when the
player is free the way around is decided and walked as above (``DetourRun.sign``). "Pressed UP:
walked into the sign at (16,16) and read it, without moving, then its text was closed and you were
walked around the sign to (16,15) in 4 steps." A refusal is told as for a block ("You were not
walked around the sign: (16,13), where these presses would have ended had nothing been in the way, is
a door, and a way around never goes through one."); the game then does exactly what it did without the switch. With
auto-advance off the text stays open and nothing changes.

Choosing from a menu (WP7.29, the ``menu_choice`` switch)
========================================================

A ``Choose`` item (``{"choose": "NAME"}``; the core passes one only with the switch on) counts as
one press. ``_choose`` runs it on the settled screen:

- The menu: ``read_mode(..., menu=True)`` at the same frame as the facts gives ``ModeState.menu``
  (``mode.Menu``: its entries, the one under the cursor, how the cursor moves). There is one only on
  an idle MENU or QUESTION screen that the reader lists (``mode.py``, "Menus as choices"); otherwise
  nothing is pressed (``no_menu``: "Could not choose "bag" because no menu is open.").
- The name (``match_choice``): the line as the menu lists it, else the label, without regard to case,
  accents or spaces; else a label that starts with it; else one that holds it. Several entries that do
  not read the same: ``refused``, ambiguous ('"po" could mean POKéDEX or POKéMON; nothing was chosen.
  Send one of these.'); none: ``refused``, unknown ('"RUN" is not an entry of this menu, so nothing was
  chosen. The entries are: SCRATCH, GROWL.'). Both press nothing.
- An item of another bag pocket: LEFT or RIGHT, one pocket at a time, each checked, until the pocket
  is the item's.
- A bag pocket's name (``pocket_named``: "POKé BALLS", "key items pocket", ignoring case and accents,
  never a name that is also an entry's whole label or line): the same LEFT and RIGHT and no A; ends
  ``pocket``, "The pocket changed to POKé BALLS." ("The bag already shows the KEY ITEMS pocket, so
  nothing was pressed." when it did), and the act goes on (WP7.41).
- The cursor: one press at a time toward the entry (``_cursor_toward``: UP or DOWN in a column, the
  shorter way round when the menu wraps; the row then the column on a grid such as the battle menus
  and the blackboard), each pressed, settled and judged by the stop policy like a model press, and the
  menu read again after it. The cursor is read from the game every time, so the move list's remembered
  cursor (``gMoveSelectionCursor``) and the start menu's are where the moves start. A press that did
  not move the cursor (an edge without wrap) is not tried again until it moves; with nothing left to
  try, or the menu gone or changed under it, ``stuck``, and no A.
- A is pressed only when the reading right before it has the cursor on the entry (never on a guess),
  and is judged by the stop policy as any A. The ``Choose`` is listed once in ``executed``; its presses
  are records (``PressRecord.choose``) and ``details['chooses']`` holds, per choose, the name, how it
  ended, the menu's detail, the entry, the pocket opened, the stop event and the moves pressed.

What ends the act is the policy table's, with one exception for a chain of chooses (below): a stop
event of the A (a submenu opening after a menu, row 14; a new question, row 6; a mode change) drops the
items after it as for presses, while FIGHT then a move (row 13), a message after a choice (row 15) and
an answer's reply (row 9) go on, and the next choose is matched against the menu on screen when it
runs. A choose that pressed no A ends the act with ``choice_failed``, also as the last item.

A chain of chooses (WP7.32). The stop rule is there so that a queued blind A never lands on a menu the
model has not seen; a choose is not blind (it reads the menu when it runs, matches by name and presses
nothing when the name is not there). So when a choose's A was stopped by row 14 (a submenu or new list:
the bag from the battle menu, the party list from the start menu, a Pokémon's submenu, "Move to
where?"), row 10 (a menu after a question: the party list after the item submenu's USE, the bag after
the Mart's SELL) or row 6 with no message printed on the way (a question that is not yes/no: the item
submenu after an item), *and the next item is also a* ``Choose``, *and* the settled screen is idle with
a menu the reader lists (``ModeState.menu``), the act goes on and that choose picks from the new menu
(``ChooseRun.went_on`` holds the row; ``details['chooses']`` keeps one entry per choose). Everything
else stops exactly as before:

- A yes/no question (``_is_yes_no``: the details ``yes_no``, ``battle_yes_no``, ``save_dialog``, or
  any menu whose entries are just YES and NO) always stops the act, so the model reads what it is
  asked ("Throw away 1 of this item?", "Would you like to save the game?", the Mart's price) before
  answering. The entries of a yes/no say nothing by themselves; the question does. The item submenu
  (USE, GIVE, TOSS) is a question to the policy table, but its entries are named actions, so it chains.
- A button, a walk or a go_to after a choose that opened a new menu stops as before (row 14 etc.).
- A screen choose does not read (a quantity box, the naming screen, a summary, an unread screen), a
  message printed on the way to the new menu (a battle turn, row 8), a map or coarse mode change (row
  1, 2: a battle starting or ending, control back in the field) all end the act.
- A choose whose name is not in the new menu presses nothing and ends the act with ``choice_failed``;
  the feedback still says what the chooses before it did.

START pressed free in the field that opens the start menu, idle and listed, with a ``Choose`` next goes
on the same way (WP7.48, ``Executor._start_goes_on``; ``details['went_on']`` lists such presses): START
then {"choose": "BAG"} opens the bag in one act. START then a button still stops.

When a choose's A ends the act with items left, the feedback adds one sentence: "A yes/no question came
up after TOSS, so the action you sent after it was not run: answer it yourself." or "The screen changed
after GROWL, so the 2 actions you sent after it were not run." (``_cut_sentence``; ``ChooseRun.cut``,
``held``). Replays of trials logged before WP7.32 diverge at the turns whose chains were cut. An ending that
asks for the items again ("send it again now that the battle menu is open") does so only when the first of them
works on the screen that is open; a walk left at the battle menu is to be sent "once the battle is over" (WP7.95).

Any other act a stop event ended with actions of the reply left says so too, in the same form
(``_not_run_sentence``, ``details['not_run']``; WP7.48: Qwen 4 35B sent START then a choose and was told
only that the start menu opened, and sent the same chain again): "The start menu opened after START, so
the action you sent after it was not run: send it again now that the menu is open.", "The menu closed
after B, so the 2 actions you sent after it were not run: send them again now that you can move.", "The
place changed after LEFT, so ...", "UP was blocked, so ...", "A battle started after the walk_to, so
...". After an item that could not be done (a choose, type, walk or explore that failed): "The action
you sent after it was not run either." The count is of the actions as sent, past the one that stopped (the
rest of a press with a count is told by its own phrase, "moved 1 of 3 steps"). The phrase (``_choose_phrase``) is the A's own result word
for word where it names the choice ("chose GROWL and the turn played out", "SCRATCH has no PP left, so
no move was used", "answered YES", "sent out CHARMELEON in place of CATERPIE, ..."), else "chose X:"
and what the A did, without the cursor ("Chose BUY: the shop's item list opened.", "Chose POKé BALL
from the POKé BALLS pocket: an item submenu opened.", "Chose CANCEL: went back to the start menu.").

Turning in place (WP7.82, the ``turn_action`` switch)
====================================================

A ``Turn`` item (``{"turn": "DOWN"}``; the core passes one only with the switch on) counts as one press. The
normal press of a direction is held 12 frames, which turns the player and walks a tile when the way is open, so
something on open ground (a hidden item on grass) could never be faced: Terra lost some 250 turns to the PP Up of
Route 13 at (23,14), whose only open neighbour is (23,13). On foot ``_turn`` holds the direction
``TURN_HOLD_FRAMES`` frames, which only turns the player: "turned down, without a step". Facing that way already,
nothing is pressed (the same tap would take a step) and the items after it run. On the bicycle, while surfing and off
the field nothing is pressed, the feedback says so ("did not turn down: a turn is only made on foot, so get off
the bicycle first (nothing was pressed)") and the act ends with ``turn_failed``, also when it was the last item. So is a turn toward a door right ahead, or on an
exit mat toward the way out: the game takes the player through on the first frame of the press. A wild battle or a sign a turn opens is told and
stops the act as after any press. ``executed`` lists the ``Turn`` once; ``details['turns']`` how each ended. The
exploration memory is not told of the press (a turn toward a door does not try it).

Typing a name (WP7.40, the ``naming`` switch)
============================================

A ``TypeName`` item (``{"type": "SPARKY"}``; the core passes one only with the switch on) counts as one
press. ``_type`` runs it on the settled screen, reading the naming screen from RAM before and after every
press (``mode.naming_state``: the name typed so far, the template's ``maxChars``, the keyboard shown and
its key glyphs, the cursor, the template and its destination):

- No naming screen taking keys: nothing is pressed (``no_screen``: 'could not type "Ada" because no
  naming screen is open'). A text longer than ``maxChars`` (7 for the player and the rival, 10 for a
  Pokémon) or with a character no keyboard has: nothing is pressed (``refused``), and the feedback says
  what the screen takes: '"BARTHOLOMEW" has 11 letters, but YOUR NAME? takes at most 7, so nothing was
  typed'; 'the keyboard of this screen has no "é", so nothing was typed. It has A to Z, a to z, 0 to 9,
  space, . , ! ? ♂ ♀ / - … “ ” ‘ ', and the name takes at most 10 letters'. Both end the act with
  ``name_failed``, also as the last item.
- Then: B until the name is empty (what was typed before, by buttons, goes); for each letter SELECT until
  the keyboard that has it is shown (the one shown first when it has it: a space is on both letter
  keyboards), the cursor moved one press at a time (off the button column with LEFT, rows the shorter way
  round, columns without crossing the button column), A; each press checked (the name grew by that letter,
  the cursor moved, the keyboard changed). Anything else ends it as ``stuck`` with no OK pressed.
- START puts the cursor on OK (unless the game already did when the name filled up) and A presses it.
  The stop policy judges that A as any press: the screen closing is a mode change, so the items after
  the type do not run blind. An empty text presses only START and A: the name the game gives with
  nothing typed stays (the player's random default, the rival's first preset, a Pokémon's species name).
- The name the game holds is then read from RAM, not from the screen (``_name_held``): the player's
  (``SaveBlock2.playerName``), the rival's (``SaveBlock1.rivalName``), a Pokémon's nickname (the party
  member with the screen's personality), else the screen's destination buffer. The feedback is 'typed
  "SPARKY": the naming screen closed with the name "SPARKY"', or 'confirmed with nothing typed: the naming
  screen closed, and the name is "MOMO"'.

The ``TypeName`` is listed once in ``executed``; its presses are records (``PressRecord.typing``) and
``details['types']`` holds, per type, the text, how it ended, the screen's title and limit, what was
typed and deleted, the name on the screen at OK, the name read after it and every press.

Why no way was found
--------------------

A walk_to that finds no way, and a go_to that can reach none of its exits, say why
(``pathfind.why_no_way``): what stands at a named tile is in the way (a way exists without
the people; the tile is named when one of them alone closes it, and since WP7.66 every one that alone does, a
tree or a rock first, at most ``pathfind.MAX_BLOCKERS``: "the way opens if any one of these is gone: a small tree
is on (30,3); a person (camper) stands on (28,4)"); the tile cannot be stood on and no tile next to it can be reached, with the nearest
tile within ``pathfind.NEAR_TILES`` that can; or the tile can be stood on but nothing on this map
connects it to the player. ``details['walks']`` has ``why`` and ``near``.

Two sentences more, from the exploration memory only (WP7.47). When the tile lies in another part of a
place of several parts (``parts.other_part``: its own part, else the one part its neighbours share, and
seen), the walk says which part and how the ways used reach it, in the explored text's words: "(24,6) is
in the middle part of this place: no way you have used reaches the middle part." (in the Gemma 12B game
of Dec 4, 2026 the model sent walk_to (24,6) on Mt. Moon B2F ten times from the north-east and south parts
over 180 turns, told each time only that the tile could not be stood on). When the tile cannot be stood
on, the memory holds nothing named there in this place (an exit, a sign, a person, a tile looked at), and
exactly one other place holds something named at the same coordinates, that place's tile is named as for
a tile off the map (``Explorer.where_else``): "In B2F, (31,11) is stairs or an entrance that leads here."
Since WP7.82 it is also said, whatever this place holds at the tile, of the place just left (``Explorer.led_here``): Luna
sent walk_to (3,2) on Victory Road 2F (T50240, T50246) meaning 1F's stairs, which had just brought it up.
(walk_to (31,11), B2F's stairs, sent three times from B1F). Two or more such places: nothing is added.
``details['walks']`` has ``part`` and ``elsewhere``.

Stops and people off the screen (WP7.20)
----------------------------------------

Every plan of a walk_to, a go_to (and its choice of exit) and a way around goes through
``pathfind.plan_avoiding`` with two things to keep off where it can: the tiles where the exploration
memory holds a stop in force on this map (``Explorer.active_stops``: a step there started a message
by itself and the game walked the player back, met twice with the same words or within the last
acts; ``explore.py``, "Stops that hold"), and the map's objects not loaded now, at their template
tiles (``pathfind.read_unloaded``; ``gObjectEvents`` holds only the people near the screen, so a
plain plan walked into the old man of Viridian City once he came into view). A way that keeps off
both is taken, else one that keeps off the people only, else the stops only, else the plain way:
a stop can end without anything the memory watches, so a walk whose target lies past one is never
refused. When the way taken steps on a stop, the feedback says so after the walk phrase: 'The only
way found crosses (22,11), where you were stopped before by "I absolutely forbid you from going
through here!" (2 times, last 3 turns ago).' (the memory's words at plan time; once per stop and
act, only for a walk that pressed something). A go_to prefers an exit whose way crosses no stop
among those with the fewest exits to go. A way around that keeping off them makes longer than its
cap is planned plainly instead (``WalkRun.plain``). ``details['walks']`` gives ``avoid`` (the
stops, the count of objects not loaded, and which try of ``pathfind.AVOID_TRIES`` found the last
plan) when there was anything to avoid, and ``over_stop``. With nothing of either on the plain way,
the way is the plain plan's, so walks elsewhere are unchanged.

Notes on the map (``ActResult.blocked_note``)
=============================================

``ActResult.blocked_note`` carries the sentences of an act that come from the text map's own
classification (``tilemap.py``, in its legend's words). They are read right after the press they
are about, whatever the help switches say; the core shows them only with ``action_feedback`` and
``tile_grid`` on (and logs them in ``extra["blocked_note"]`` always). At most one of the first
four, then the others:

- A blocked move: when a direction press is blocked, or a walk ends ``blocked``, one sentence on
  what stands on the tile the player tried to enter, for the *last* blocked move of the act (None
  when the kind cannot be told; ``tilemap.blocked_note``): "A ledge is in the way at (34,12): it
  can only be jumped down from above." / "A person (boy) is in the way at (x,y)." / "An object
  (small tree) is in the way at (x,y): face it and press A to check it." / "A sign is in the way
  at (x,y): signs cannot be walked onto. Press A while facing it to read it." (or "It can be read
  from below.", "It cannot be read.") / "A counter is in the way at (x,y): talk across it." / "A
  door is in the way at (x,y): walk up into it." / "Water is in the way at (x,y): it cannot be
  walked on." / "A wall is in the way between (x,y) and (x,y)." / "The edge of this place is at
  (x,y): no other place connects there." / "The tile at (x,y) is on another level: you cannot step
  onto it from here." / "The tile at (x,y) is blocked (# on the map; ? when A can look at it): it cannot be walked on."
  with, when A starts something there (a bg event that is not a hidden item, or a metatile script:
  a bookshelf, a PC, a machine), " Something there can be looked at: press A while facing it." (or
  "... with A from below."). Standing on an exit mat or stairs with another way to use them adds
  " You are on an exit mat: press DOWN to use it.".
  The act's later presses can make it stale (WP7.94, item 168): a note that says to press A at its tile
  (``A_ADVICE``: an object, a boulder, a sign, a counter, a tile to look at) is left out once an A in the
  field facing that tile opened something, and a note on someone or something is left out when nobody
  stands on its tile at the act's end, on the same map (an item ball taken, a person who walked off);
  only a stairs or exit-mat sentence is kept. Qwen 4 T17252 had checked the item ball, got the Secret
  Key, and was still told "face it and press A to check it". A person's note gives no advice, so it
  stays while they stand there.
- An A that did nothing: A in the field that left the player on the same tile, facing the same
  way, with nothing opened (``tilemap.facing_note``): "Nothing to interact with: the tile in front
  of you, (34,12), is a ledge." (open ground, tall grass, a blocked tile (#), water, a door, an
  exit mat, a counter with nobody across it, a sign that cannot be read from this side, a person
  or object by its word). It agrees with the "Next to you" line (WP7.11): on an exit mat facing its
  way out, "Nothing to interact with: you stand on an exit mat, and the tile in front of you,
  (30,63), is the way out: press DOWN to leave (A is not needed)."; a door, stairs, a ledge or a
  sign that the facing press would use names that press. An A at the tile a block was just
  explained for keeps that explanation.
- A walk that ended beside its target (WP7.21): when the act's last item is a ``walk_to`` whose
  target cannot be stood on and the walk ended beside it, facing it (or the player already stood
  there), the same classification said of the target tile (``tilemap.blocked_note(...,
  target=True)``: "is" for "is in the way"): "A sign is at (4,7): signs cannot be walked onto.
  Press A while facing it to read it." / "The tile at (5,7) is blocked (# on the map): it cannot
  be walked on." / "A person (old man) is at (x,y)." A sign that opened on the last turn is told
  by the feedback ("then walked into the sign ..."), and gets no note. Until WP7.21 such a walk
  had no note at all, since no move was blocked: a small model sent ``walk_to [5,7]`` at a wall
  beside a door and went on calling it a door.
- The way back: when the act's last map change left the player where it put them (any later
  presses moved nothing) and the player is free, ``tilemap.way_back`` looks at the tile under the
  player and the four around for a warp whose destination is the map just left: "You are right
  outside the door of Viridian City - Mart: UP goes back in." / "You are on the exit mat back to
  Viridian City: DOWN goes back there." / "The way back to X is next to you: LEFT goes back
  there." Added after any other note. Met: about 60 turns of one real run walked straight back
  into the building just left (the Mart about 12 times). Since WP7.12 it reads the exploration
  memory's count of passes through that exit (``explore.py``, "Doors used again and again"):
  given only while the exit has been used at most twice either way; from the third pass within
  the last 20 acts it is the count instead, with no advice: "You have gone through the door between
  Pallet Town and Pallet Town - Professor Oak's Lab 6 times in the last 9 turns." ("the exit mat",
  "the stairs", "the entrance"; for a door the place with the door, outside, comes first, else the
  two names in alphabetical order, so the sentence is the same both ways); otherwise nothing. A
  small model followed the old sentence literally, in and out of one door about 30 times. Until
  WP7.19 the sentence named one end only ("You have gone through this door 3 times in the last 12
  turns; it leads to Viridian City and back."), and on entering the Mart it named the city just
  left, read as where the door leads.
  The count sentence and its exit's tile are kept in ``Executor.repeat_note`` for the act (WP7.15:
  the adapter's departure note about the same door replaces it when the core shows that note).
- The same text again (the adapter adds it, WP7.12): when the last conversation that ended in the
  act showed the same text as at least the 3 before it with the same person or thing: "The item
  ball at (8,4) showed the same text as the last 3 times." / "The fat man at (13,17) said the same
  as the last 4 times." Signs too (WP7.21, ``explore.Explorer.same_sign_note``), from the third
  reading in a row with the same text: "The sign at (4,7) showed the same text as the last 2 times
  you read it ("RED's house")."

Feedback line
=============

Built from what was read, never guessed: each press becomes an event (moved, blocked,
entered a map, a battle started or ended, a dialog opened, advanced or closed, a question
appeared or was answered, a menu opened or closed, the cursor moved, the bag's pocket changed
("the pocket changed to KEY ITEMS, cursor on ..."), the turn played out, the screen changed,
nothing changed); runs of the same event are merged; then the changes
over the whole act in money, bag, party, levels, evolutions and HP are added. When the harness
cannot tell what changed it says that the screen changed, or nothing at all beyond the presses.

Battle and menu results (WP2.14), each checked in the emulator (tests/test_results.py):

- A on the move list names the move: "chose EMBER and the turn played out". When the move under
  the cursor has no PP (its ``PP 0/25`` line) the game prints "There's no PP left for this move!"
  and opens the list again: "EMBER has no PP left, so no move was used".
- A on FIGHT while the player's battler is under Encore (``party.Battler.encored_move``, from
  ``gDisableStructs``): the game opens no move list and uses the encored move at once, so the result
  is "chose FIGHT: WARTORTLE is under Encore, so FIGHT used BUBBLE at once, with no move list" (",
  and the turn played out" when it did). A choose naming a move right after such a FIGHT is not run
  and is no failure (``ChooseRun.ended`` ``encore``); when it named another move the feedback adds
  '"BITE" was not used: under Encore only BUBBLE can be' (WP7.36). Before, in the Gemma 4 12B run of
  Dec 2, 2026 (turns 749 and 784), the act read 'Chose FIGHT: battle text appeared, then could not
  choose "Bubble" because text is on the screen' and ended ``choice_failed``, though the turn had
  played. The facts line of the active Pokémon ends "Encore: FIGHT uses BUBBLE (3 turns left)".
- A move chosen and then not used (WP2.21): "chose BUBBLE, but WARTORTLE was fully
  paralysed and did not move, and the turn played out"; likewise "was asleep", "was frozen",
  "flinched", "hurt itself in its confusion" and "was immobilised by love". Told from RAM, never
  from the text: every battle frame of a press (``Executor._probe_not_used``) reads the player's
  battler 0 in ``gProtectStructs`` (``prlzImmobility``, ``confusionSelfDmg``, ``loveImmobility``,
  ``flinchImmobility``, set by ``AtkCanceller_UnableToUseMove``) and, while ``gBattlerAttacker`` is 0,
  whether ``gBattlescriptCurrInstr`` is inside ``BattleScript_MoveUsedIsAsleep`` or
  ``BattleScript_MoveUsedIsFrozen`` (sleep and freeze set no flag). The flags live only until
  ``TurnValuesCleanUp`` at the turn's end, before the next action menu, so the settled readings
  never show them; and only frames of the turn the press began count
  (``gBattleResults.battleTurnCounter`` unchanged), so a locked move's next turn is not mixed in.
  The cause is kept in ``PressRecord.passed`` (``PASSED_NOT_USED`` + cause) and in
  ``details['not_used']``. Before, in the Gemma 4 12B game of Dec 3, 2026 (turns 2654 to 2659),
  a fully paralysed WARTORTLE read "chose BUBBLE and the turn played out" with the game's "WARTORTLE
  is paralyzed! It can't move!" only in the text seen. Other reasons a chosen move is not used
  (Disable, Taunt, Imprison, Truant, disobedience) are not told, nor anything in a double battle.
  WP7.68 adds "was too scared to move" (a GHOST the game cannot identify: ``BattleScript_TooScaredToMove``
  while ``gBattlerAttacker`` is 0); in the GPT-6 Luna game of Dec 9, 2026 (T13039, T13067 and 22 more) it read
  "chose RAZOR LEAF and the turn played out". The GHOST's own turn, "GHOST: Get out…… Get out……", is in the
  text seen.
  WP7.88 adds "fainted before it could move": battler 0's HP reached 0 on a battle frame of the press's turn while
  ``gCurrentTurnActionNumber`` was still before battler 0's move in ``gBattlerByTurnOrder`` (Terra, Dec 14, 2026,
  T31962, T31964, T31971, T31973: "chose SLEEP POWDER and battle text appeared", then "Your Butterfree HP 60→0/60
  (fainted)", the foe's move first).
- What the foe did that the HP changes do not show (WP7.68, ``Executor._probe_foe_turn``, read on every battle
  frame): a foe trainer's item, "COOLTRAINER COLBY used Hyper Potion on Tentacruel at the start of the turn."
  (before, only "Foe Tentacruel HP 5%→72%"), and a Pokémon of the player's dragged out by Roar or Whirlwind,
  "Foe Pidgey's WHIRLWIND dragged out DIGLETT in place of VENUSAUR." A switch the drag undid names the Pokémon
  the player sent out ("sent out VENUSAUR in place of DIGLETT"; it had read "sent out DIGLETT in place of
  DIGLETT"), and a name two party members share gets the number: "DIGLETT (party member 5)".
- RUN that did not end the battle (WP2.22, ``_run_words``): "chose RUN, but could not get away"
  (``gBattleStruct->runTries`` went up with ``gBattleOutcome`` still 0, read on every battle frame of the
  press by ``Executor._probe_run``), "chose RUN, but there is no running from a trainer battle, so no turn
  was used", and "chose RUN, but JIGGLYPUFF could not escape, so no turn was used" (a trapped Pokémon).
- B or CANCEL on the Pokémon list the game opened after "Will RED change POKéMON?" YES (WP2.22,
  ``_kept_in_words``): "kept WARTORTLE in; the foe's Voltorb Lv 11 came out in place of Magnemite, which
  had fainted"; no turn is claimed, as none is for a Pokémon sent out there (WP2.15).
- A double battle (WP2.26; the Sol game's Lea & Jed battle, turns 1462 to 1490). A on the target
  choice (``battle_target_menu``, read since then): "chose LEECH SEED on foe RAPIDASH (right) and the
  battle menu opened for MEOWTH" or "... and the turn played out"; A on the move list or the target
  choice that opens the other Pokémon's menu says whose ("the battle menu opened for MEOWTH"; it had
  read "went back to the battle menu"), and B on the second Pokémon's menu "went back to the battle
  menu for VENUSAUR". A turn that first sends out the Pokémon the partner's SHIFT chose keeps those
  words ("chose SAND-ATTACK on foe RAPIDASH (right); sent out VENUSAUR in place of SPEAROW, then battle
  text appeared"). The HP changes tell a Pokémon that fainted and left its place empty (absent at the
  end): "your Spearow HP 34→0/53 (fainted)", "foe Rapidash HP 8%→0% (fainted)"; they had been left out.
- A quantity box (the Mart's, the bag's toss and sell): "the amount is now 6 (¥1800)" (the
  amount line of ``mode``'s text, with the price where there is one).
- B on the bag's item submenu: "went back to the bag, cursor on POTION x5" (row 12).
- A battle the game plays by itself (``mode.is_demonstration``: the old man's catching
  demonstration, a Pokédude battle) is said to be someone else's: "the old man's catching
  demonstration started: he battles a wild Weedle Lv 5 and you only watch" / "... ended, the
  old man caught the Pokémon (his battle, not yours: your party did not change)". Its frames do
  not count toward the settle cap (``DEMO_CAP`` instead), so the old man's scene settles.
- The Hall of Fame and the end credits (WP7.88, ``mode`` details ``hall_of_fame`` and ``credits``): their frames do
  not count toward the settle cap (``ENDING_CAP`` instead) and the quiet rule never ends them, so the Hall of Fame's
  A runs the whole credits in one act, to THE END (about 15,300 frames, 10 s): "the end credits began, and now THE
  END is on the screen"; A there: "the end credits ended, and the game restarted from its title screen" (A, or 600
  frames, ends them; pret src/credits.c). Their scenery maps are no places entered and no memory (the facts read
  them as before the world, ``data["credits"]``), auto-advance never presses A on either, and "The game moved you"
  is not said of them. Before, in Terra's game of Dec 14, 2026 (T32144 to T32216): "Pressed A: entered Viridian
  City", "The game moved you from (18,16) to (31,29)", about 70 turns of A, B and START. The main menu after them
  (``main_menu``) takes a ``choose`` (T32218 had read "no menu the harness can read is open").
- Scenes that went by inside one settle, which neither settled reading shows
  (``PressRecord.passed``, sampled every frame): "a trainer saw you and walked over to you, then
  a dialog opened"; "advanced the text, then the old man's catching demonstration played out
  (his battle, not yours: your party did not change)". The same words go into the auto-advance
  sentence.
- A battle whose end goes into an evolution: "the battle ended: you won, then an evolution
  started"; the changes say "Charmander evolved into Charmeleon." Party names in the changes
  are the party lines' names (``Charmeleon grew to Lv 16.``).
- The naming screen (WP7.25; until then every letter typed read "the screen changed", and in the
  Nov 30 Qwen 3.5 9B run the model typed "AAAAAAAAAM" over 13 turns): from the name and keyboard
  in ``mode``'s text before and after (``_naming_event``): 'typed "AAA"', 'deleted the last
  letter, "A"' (B, or A on BACK), the name said once after the last change (': the name is now
  "AA" (2 of 10 letters)'); a full name's last letter replaced by A on a key ('the name was full,
  so "z" replaced its last letter, "b"'); ", and the cursor moved to the OK button" (the game does
  it when the name is full); "the keyboard changed to lower, cursor on b" (SELECT or the page
  button); 'chose OK: the naming screen closed with the name "AAM"' / "... with no name typed".
- The Easy Chat screen (WP2.24, ``_easy_chat_event``; until then "the screen changed" after every
  press, and Qwen 4 35B guessed buttons there for 8 turns in bench M2): 'chose "ATTACK" for word 1: the
  profile on screen now reads "ATTACK A POKéMON FRIEND" (kept only after OK, then YES)', "the lists of
  words opened to replace word 1", "chose BATTLE: its list of words opened", 'the question "Quit
  editing?" appeared', "answered YES: the PROFILE screen closed and your profile was not changed" (or
  'is now "..."' after OK, then YES).


What a direction press did on the way (``_events``, WP2.13). A direction press can move the
player *and* end in something else; the step is counted whenever the position changed in that
press (before WP2.13 it was dropped: "Moved 3 of 4 steps left, then a battle started" for four
tiles; 114 such turns in the Nov 28 to 29 logs):

- a step, then a battle, a dialog, a scene: "Moved 4 steps left, then a battle started (...)";
- a turn alone, then a battle: the game checks for a wild encounter at the end of a turn too
  (``checkStandardWildEncounter`` is set at ``T_TILE_CENTER``, which a turn reaches:
  ``UpdatePlayerAvatarTransitionState``), so "Pressed LEFT: turned left, then a battle started";
- a sign walked into (``TrySetUpWalkIntoSignpostScript``: facing north or south only, Pokémon
  Center and Mart signs facing north only, never with LEFT or RIGHT held; also at the end of a
  step or turn that leaves the player facing it): told by the game's own flag
  ``sMsgBoxIsCancelable``, which only ``SetWalkingIntoSignVars`` sets and every new script clears.
  "Pressed UP: walked into the sign at (24,26) and read it, without moving." / "Moved 2 steps down,
  then read the sign at (9,11) by walking into it.";
- the walk away from a sign's text (the game closes it when a direction other than the facing one
  is pressed, ``FieldInput_HandleCancelSignpost``, and the player moves): "Pressed LEFT: the dialog
  closed and you can move, then moved 1 of 2 steps left.";
- a step over the map's edge (the tile ahead was outside the map's size, read at the start of the
  act) is a step: "Moved 1 of 4 steps down, crossing into Route 1."; a door, stairs or exit mat
  is entered by its press, which is counted as used: "Moved 2 steps up, then entered X." for UP x3.
- A press that enters a map left in this act or the two before adds ", the place you just left"
  ("Pressed DOWN: entered Viridian City, the place you just left."). The executor keeps the act
  each map was last left in (``Executor._left``); loading a state forgets it
  (``forget_text_boxes``), so a replay from a checkpoint says the same, and so does an act that
  starts anywhere but where the last one ended (a state loaded behind the executor's back).

Spinning floors (WP7.60)
========================

During a direction press in the field and its settle, every frame reads the player object's tile and its
``currentMetatileBehavior`` (``Executor._probe_trail``); a press whose trail reaches a spinning arrow is a
slide (``SlideSeen``, ``PressRecord.slide``), never "blocked" even when it ends where it began (``decide``'s
``slid``), and is told as "stepped onto the spinning arrow at (10,14) and slid up to (10,13), where you
started, a stop tile" (also before a battle or a dialog it ran into). The settle waits for the whole slide
(the mode reader does not report idle between its tiles). A walk plans a press onto an arrow as one step
ending where the slide ends (``pathfind`` "Spinning floors"), checks every tile of it for people before the
press, and adds "On the way the spinning arrows at (8,11) and (4,9) slid you along."; a walk_to an arrow
stands beside it and its note says where a step onto it slides. A leading run of presses that steps onto an
arrow is never walked around (refusal ``spin``, not told).

Surfing, the bicycle and Strength (WP7.61)
==========================================

Surfing moves a tile in 8 frames and the bicycle in 6, so a 12-frame press went two tiles. A field direction
press holds ``profile.fast_hold_frames`` (4) on the bicycle and while surfing toward the way the player faces;
a surfer turning keeps ``press_hold_frames`` (its turn takes 8 frames before the tile): one press, one tile
(``Executor._direction_hold``; measured on Route 19's water and Route 18, both ways and turning). A press that
went two tiles is a ledge jump only when the player object went over a ledge tile (``PressRecord.ledge``,
``Executor._over_ledge``). On the bicycle, a press after which a Cycling Road slope carried the player south
is told "moved up to (12,158), then the slope carried you down to (12,159), where you started" (``roll``), not
as a block. A press toward a boulder with Strength in use that moved it (``Executor._boulder_ahead`` before,
``_take_push`` after: the boulder object one tile on, or gone with a hole under that tile) is a push
(``BoulderPush``): "pushed the boulder from (13,16) to (13,15)", "... onto the hole at (6,18), and it fell
through"; it is not a block (``decide``'s ``pushed``), so the act goes on, and a leading run that pushed is
never walked around (refusal ``pushed``, not told). The result says when the player got in or out of the water
or on or off the bicycle (``_travel_sentence``).

Riding the slope (WP7.63)
=========================

On a Cycling Road slope (``MB_CYCLING_ROAD_PULL_DOWN``; ``pathfind`` "Cycling Road slopes") the bicycle rolls down
whenever no direction but DOWN is held, and a held UP, LEFT or RIGHT moves it a tile every 16 frames
(``profile.slope_tile_frames``, measured): it can stop only on level ground or "parked" above something that refuses
it, and the harness never holds B. A field direction press of the bicycle that starts on a slope tile or presses
into one is a ride (``Executor._ride_slope``): UP is held until the bike enters ground that is not a slope (let go as
that step begins, so it stops there) or goes no further (``slope_tile_frames`` and 2 frames without a new tile), LEFT
or RIGHT until its step to the next tile begins, DOWN ``fast_hold_frames``; any ends when the field is no longer free
(a battle, a trainer who saw the player, a message) or at ``SLOPE_CAP`` frames. When the next item of the act is
UP, LEFT or RIGHT (``_HOLD_ON``; for a walk, a ``hold`` step) and the ride moved the bike and left it on a slope
tile, the button stays held (``_kept``): no settle, a ``held`` settle record, and the next press switches the key at
once, as a player rolls a thumb over the pad; the bike rolls only where the pad is let go. A button is never held past
the end of an act (``_let_go``), and a walk lets go before it plans again. Each such press records a ``SlopeRide``
(``PressRecord.ride``) and is told "rode up the slope to (12,138), where the way up was blocked, then the slope
carried you down to (12,159), where you started", "moved right to (14,136), then the slope carried you down to
(14,159)", "could not ride up from (11,138), and the slope carried you down to ..."; a press that kept the pad held
adds ``SLOPE_HELD_SENTENCE`` once, a walk that rode the slope ``SLOPE_WALK_SENTENCE``, and a press that crossed into
a map whose slope then carried the bike says where ("There the slope carried you down to (3,136)."). A parked bike
reads free and idle (``mode._parked_on_slope``). A leading run on or onto a slope is never walked around (refusal
``slope``, not told). Not driven: an Acro Bike (FireRed has none), B held by the model during a ride.
"""
from __future__ import annotations

import json
import re
import struct
import unicodedata
from dataclasses import dataclass, field, replace as _replace
from typing import Any, Callable, Sequence

from PIL import Image

from harness.core.interfaces import (MAX_PRESSES_PER_TURN, WALKS, ActResult, Button, Choose, ClaimTest, Explore, GoTo,
                                     Press, Turn, TypeName, WalkAround, WalkTo)
from harness.gen3 import mode as gmode
from harness.gen3 import parts as _parts
from harness.gen3 import pathfind
from harness.gen3.explore import (BROKEN_ICE, K_DOOR, K_EDGE, K_ENTRANCE, K_MAT, K_STAIRS, REPEAT_PASSES, WAY_BACK_USES, Explorer,
                                  _shortener)
from harness.gen3.places import PlaceGuide, is_edge, is_walk
from harness.gen3.tilemap import (AVATAR_FLAG_BIKE, AVATAR_FLAG_SURFING, AVATAR_FLAGS, AVATAR_OBJECT_ID, COUNTER, DOOR,
                                  MAP_OFFSET, OBJ_CURRENT, OBJ_MAP_GROUP, OBJ_MAP_NUM, OBJ_CURRENT_BEHAVIOR, OBJ_FACING, OBJ_FLAGS0, OBJ_GRAPHICS_ID,
                                  OBJ_LOCAL_ID, OBJECT_EVENTS_COUNT, OBJECT_EVENT_SIZE, PRESS_WARP, SPIN_STOP, STEP_WARP, ICE, THIN_ICE, CRACKED_ICE, _JUMP_FROM, _behaviors,
                                  _field_tables, blocked_note, facing_note, flash_level, mover_at, object_at, object_word, underfoot_words,
                                  on_tile_words, strength_on, read_tilemap, predict_step, _person_words, no_surf_ahead, FieldGrid,
                                  way_back_exit, STAND_ON_WORDS, VIEW_DOWN, VIEW_LEFT, VIEW_RIGHT, VIEW_UP)
from harness.gen3.act_watch import elevator_sentence, pc_sentences, read_watch
from harness.gen3.ground import GroundWatch
from harness.gen3.facts import BADGE_NAMES, Facts, fingerprint, place_label, read_facts
from harness.gen3.boxes import slot_words
from harness.gen3.party import _display_name, shown_member
from harness.gen3.mode import (ADVANCE_TEXT, BATTLE, BOX, COLUMN, MAP, MAP_GRID_HEIGHT, MAP_GRID_WIDTH, OVERWORLD,
                               REGION_MAP_HOLD_FRAMES, ROW, Choice, Menu, ModeState, read_mode)

# --- Tunables -------------------------------------------------------------------------------

SETTLE_CAP = 1800          # frames; AGENTS.md "Settling policy"
DEMO_CAP = 3600            # frames of a demonstration battle in one settle (the old man's takes about 1,700)
ENDING_CAP = 20000         # frames of the Hall of Fame and the end credits in one settle (WP7.88: about 15,300 from
                           # the Hall of Fame's A to THE END, measured on Terra's game of Dec 14, 2026)
ENDING_DETAILS = frozenset({"hall_of_fame", "credits"})
IDLE_FRAMES = 2            # consecutive idle frames that count as settled
SLOPE_CAP = 4000           # frames one press may be held on a Cycling Road slope (Route 17 climbed whole: about 2,600)
QUIET_FRAMES = 30          # consecutive frames of unchanged control signature on a never-idle screen
FACTS_RETRIES = 8          # frames to step when facts advise a re-read (lag frame, torn party slot)
MAX_SEEN_TEXTS = 16
MAX_SEEN_CHARS = 200       # per text
MAX_INTRO_SEEN_CHARS = 400 # per text, in an act that starts in the new-game intro (its pages are long; WP7.40)
FEEDBACK_SEGMENTS = 6      # merged events kept in the feedback line before eliding the middle
AUTO_CAP = 80              # auto-advance presses per act (see "Auto-advancing text")
AUTO_MAX_SEEN_TEXTS = 96   # seen texts kept when auto-advance is on: paged text must not be lost

# Stop events (ActResult.stop_event)
MAP_CHANGED = "map_changed"
MODE_CHANGED = "mode_changed"
BLOCKED = "blocked"
DIALOG_CHANGED = "dialog_changed"
WALK_FAILED = "walk_failed"     # a walk_to that could not start or was cut by its cap (see "Walking")
CHOICE_FAILED = "choice_failed" # a choose that pressed no A (see "Choosing from a menu")
EXPLORE_UNAVAILABLE = "explore_unavailable"   # an explore on a turn it is not offered (see "Exploring")
TEST_UNAVAILABLE = "test_unavailable"         # a claim's test with no offer open (see "Testing a claim")
MAX_TEST_EXITS = 6                            # exits one test goes through at most (harness.gen3.claimtest)
TEST_LEG_STEPS = 160                           # steps one leg of a test walks at most (a walk_to: 64)
NAME_FAILED = "name_failed"     # a type that confirmed no name (see "Typing a name")
TURN_FAILED = "turn_failed"     # a turn that pressed nothing (see "Turning in place")
TURN_HOLD_FRAMES = {"foot": 4, "bicycle": 0, "surfing": 0}
"""Frames a turn holds its direction, by the way the player moves; 0: refused, as the brief of WP7.82 asks. Verified: on
foot and while surfing 1 to 8 frames only turn the player, on the bicycle only 1 does (2 take a step; not on a slope)."""
CHAIN_ROWS = frozenset({6, 10, 14})   # policy rows a choose's A may end on and the next choose still run
YES_NO_DETAILS = frozenset({"yes_no", "battle_yes_no", "save_dialog"})

DIRECTIONS = {Button.UP: (0, -1), Button.DOWN: (0, 1), Button.LEFT: (-1, 0), Button.RIGHT: (1, 0)}
_DIR_WORD = {Button.UP: "up", Button.DOWN: "down", Button.LEFT: "left", Button.RIGHT: "right"}
FACING_DIRS = {1: Button.DOWN, 2: Button.UP, 3: Button.LEFT, 4: Button.RIGHT}   # DIR_SOUTH, NORTH, WEST, EAST
GFX_BOULDER = 97                 # OBJ_EVENT_GFX_PUSHABLE_BOULDER (include/constants/event_objects.h)
CLOSED_SLOT = -3                 # ``pathfind.Body.slot`` of a walk's ``closed`` tiles (WP7.69; not a stop, not anyone)

# Screens the mode reader never reports idle, where the quiet rule may end a settle.
QUIET_DETAILS = frozenset({"unknown"})   # the double battle's target choice was here until WP2.26, which reads it,
# and the PC's boxes until WP2.30

# Scenes a press can pass through without either settled reading showing them (PressRecord.passed)
PASSED_OLD_MAN = "old_man_demonstration"   # the old man's catching demonstration (a battle he plays)
PASSED_DEMO = "demonstration"              # another battle the game plays by itself (a Pokédude battle)
PASSED_TRAINER = "trainer_approach"        # a trainer saw the player and walked over (mode detail)
MISS_TYPE = 6                # gBattleCommunication[MISS_TYPE] (include/constants/battle_script_commands.h)
B_MSG_PROTECTED = 1          # include/constants/battle_string_ids.h
MOVE_RESULT_MISSED = 1       # include/constants/battle.h
PASSED_FOE_PROTECT = "foe_protected"     # WP7.74: gProtectStructs[1].protected set in the turn the press began
PASSED_NOT_USED = "move_not_used:"         # + a NOT_USED_WORDS key: the player's chosen move was not used
PASSED_RUN_FAILED = "run_failed"           # the game tried to run away and failed (WP2.22)
PASSED_RAN_AWAY = "ran_away"               # gBattleOutcome became B_OUTCOME_RAN: the player got away (WP2.22)

# gBattleStruct (a pointer to an EWRAM block while a battle runs, NULL after; include/battle.h struct
# BattleStruct): runTries, u8 at 0x6C (after battlerPartyOrders[4][3] at 0x60; field_78 follows
# caughtMonNick[11] at 0x6D). TryRunFromBattle raises it on every escape tried by speed, got away or not,
# and sets gBattleOutcome to B_OUTCOME_RAN in the same call when it got away (a Smoke Ball, Run Away or a
# ghost battle get away without raising it). It is 0 from the battle's start; an escape the game refuses at
# selection (a trainer battle, a trapped Pokémon) never reaches it.
BATTLE_STRUCT_RUN_TRIES = 0x6C
SPRITE_CALLBACK = 0x1C                     # include/sprite.h struct Sprite.callback
B_OUTCOME_RAN = 4                          # include/constants/battle.h
B_OUTCOME_MON_FLED = 6                     # include/constants/battle.h
PASSED_FLED_FIRST = "fled_first"           # WP7.93: the wild Pokémon fled before battler 0's chosen move came up
EWRAM_RANGE = (0x02000000, 0x02040000)

# A chosen move the game did not use (WP2.21). gProtectStructs[0] (include/battle.h
# struct ProtectStruct, 16 bytes each): (byte, bit) of the flags AtkCanceller_UnableToUseMove sets.
PROTECT_STRUCT_FLAGS = ((0, 7, "paralysis"),     # prlzImmobility
                        (1, 0, "confusion"),     # confusionSelfDmg
                        (1, 6, "love"),          # loveImmobility
                        (2, 2, "flinch"))        # flinchImmobility
# Battle scripts run only when the move is not used and that set no flag: (first label, the label after it).
NOT_USED_SCRIPTS = (("BattleScript_MoveUsedIsAsleep", "BattleScript_MoveUsedWokeUp", "sleep"),
                    ("BattleScript_MoveUsedIsFrozen", "BattleScript_MoveUsedUnfroze", "freeze"),
                    # WP7.68: a GHOST the game cannot identify (AtkCanceller_UnableToUseMove, CANCELLER_GHOST)
                    ("BattleScript_TooScaredToMove", "BattleScript_GhostGetOutGetOut", "scared"))
BATTLE_RESULTS_TURN_COUNTER = 0x13         # gBattleResults.battleTurnCounter (struct BattleResults), u8

# WP7.68: what the foe did in a turn that no settled reading shows, kept in ``PressRecord.passed`` as
# a prefix and a JSON payload. A foe trainer's item (``HandleAction_UseItem`` runs one of
# gBattlescriptsForUsingItem[1..4], the scripts from BattleScript_AIUseFullRestoreOrHpHeal up to
# BattleScript_UseFluffyTail, with gBattlerAttacker the foe and gLastUsedItem the item) and a player's
# Pokémon dragged out by the foe's Roar or Whirlwind (``forcerandomswitch``: gBattlerPartyIndexes of the
# player's battler changes while gBattlerAttacker is the foe and gCurrentMove one of those moves).
PASSED_FOE_ITEM = "foe_item:"
PASSED_DRAGGED = "dragged:"
PASSED_ITEMFINDER = "itemfinder:"           # WP7.82: + "<dings>:<up|down|left|right|star>", as the game played it
_COMPASS = {"up": "north", "down": "south", "left": "west", "right": "east"}
PASSED_LAST_OUT = "last_out:"               # WP2.30: + the species the player had out when the battle got its outcome
FOE_ITEM_SCRIPTS = ("BattleScript_AIUseFullRestoreOrHpHeal", "BattleScript_UseFluffyTail")
DRAG_MOVES = frozenset({18, 46})            # MOVE_WHIRLWIND, MOVE_ROAR (include/constants/moves.h)
NOT_USED_WORDS = {
    "paralysis": "was fully paralysed and did not move",
    "sleep": "was asleep and did not move",
    "freeze": "was frozen and did not move",
    "flinch": "flinched and did not move",
    "confusion": "hurt itself in its confusion instead",
    "love": "was immobilised by love and did not move",
    "scared": "was too scared to move",
    "fainted": "fainted before it could move",       # WP7.88: knocked out earlier in the same turn
}
B_ACTION_USE_MOVE = 0                      # include/battle.h
BM_HP = 0x28                               # struct BattlePokemon hp (u16; harness.gen3.party.BM_HP)

# --- Kinds of screen ------------------------------------------------------------------------

FIELD, TEXT, QUESTION, MENU_KIND, SCREEN = "field", "text", "question", "menu", "screen"

QUESTION_DETAILS = frozenset({"yes_no", "multichoice", "battle_yes_no", "save_dialog", "bag_submenu",
                              "pc_item_submenu", "tm_case_submenu", "easy_chat_yes_no", "berry_pouch_submenu"})
# Questions that B only closes, back to the menu they came from (row 12): the bag's item submenu
# (Task_FieldItemContextMenuHandleInput: B runs the CANCEL action, in and out of battle).
# The PC's WITHDRAW / GIVE / CANCEL box (Task_ItemPcSubmenuRun: B runs its CANCEL) is the same.
BACK_OUT_QUESTIONS = frozenset({"bag_submenu", "pc_item_submenu", "tm_case_submenu",   # TM Case: B is EXIT
                                "berry_pouch_submenu"})                               # Berry Pouch: B is EXIT
MENU_DETAILS = frozenset({
    "start_menu", "party_menu", "party_submenu", "party_reorder", "bag", "option_menu", "trainer_card",
    "summary", "battle_action_menu", "battle_move_menu", "battle_move_switch", "battle_target_menu",
    "battle_party_menu", "battle_bag", "forget_move", "naming_screen", "shop_list", "quantity", "pokedex",
    "pc_menu", "pc_item_storage", "pc_items", "pc_storage_menu", "town_map", "tm_case", "easy_chat", "pp_move_menu",
    "fly_map", "berry_pouch", "pc_box", "pc_box_menu", "pc_which_box",
    "main_menu",            # WP7.88: CONTINUE / NEW GAME after the credits' soft reset (Terra T32218)
})
START_SCREENS = frozenset({"start_menu", "pokedex", "bag", "tm_case", "berry_pouch", "party_menu", "summary",
                           "trainer_card", "option_menu"})
"""The start menu and the screens it opens (WP7.92, item 159): B on one of them that leaves the player free in the field
lets the act go on to a press or walk after it (``Executor._close_goes_on``)."""
BOX_SCREENS = frozenset({"pc_box", "pc_box_menu", "pc_which_box"})
"""The PC's box screens (WP2.30): an entry of their menus that leads back to the boxes (MOVE, PLACE, WITHDRAW, a
box to store in) does not end the act (``decide``, row 12), so a Pokémon can be moved in one reply."""
TEXT_DETAILS = frozenset({"dialog", "battle_message", "battle_level_up", "evolution", "item_scene", "level_up",
                          "trade", "egg_hatch"})
# Details whose ``text`` is a list of entries or a screen's description, not a message box.
_LIST_TEXT_DETAILS = frozenset({"start_menu", "option_menu", "party_menu", "party_reorder", "battle_action_menu",
                                "battle_move_menu", "battle_move_switch", "battle_target_menu", "battle_party_menu",
                                "party_submenu", "summary", "bag", "battle_bag", "bag_submenu",
                                "forget_move", "naming_screen", "shop_list", "quantity", "pokedex",
                                "pc_menu", "pc_item_storage", "pc_items", "pc_item_submenu", "pc_storage_menu",
                                "pc_box", "pc_box_menu", "pc_which_box", "tm_case", "tm_case_submenu", "easy_chat", "easy_chat_yes_no",
                                "pp_move_menu", "berry_pouch", "berry_pouch_submenu", "main_menu"})


def kind(ms: ModeState) -> str:
    """FIELD, TEXT, QUESTION, MENU or SCREEN for a settled mode reading."""
    if ms.mode == OVERWORLD:
        return FIELD
    if ms.detail in QUESTION_DETAILS:
        return QUESTION
    if ms.idle and ms.waiting_for == ADVANCE_TEXT:     # a box or page that A or B moves past
        return TEXT
    if ms.detail in MENU_DETAILS:
        return MENU_KIND
    if ms.detail in TEXT_DETAILS:
        return TEXT
    return SCREEN


def message_body(text: str | None) -> str | None:
    """The message part of a text: menu choice lines (``> X`` / two-space ``  X``) removed."""
    if text is None:
        return None
    lines = [line for line in text.split("\n") if not (line.startswith("> ") or line.startswith("  "))]
    return "\n".join(lines).strip("\n") or None


def _other_list(before: ModeState, after: ModeState, button: Button) -> bool:
    """Whether A on a list of choices brought the same question with other entries (WP2.30: OTHER on the
    Seagallop harbours' list turns its page)."""
    return (button == Button.A and after.detail == before.detail == "multichoice"
            and _entries(after.text) != _entries(before.text))


def box_text(ms: ModeState) -> str | None:
    """The message-box text in a reading, or None (menu listings are not message boxes)."""
    if ms.text is None or ms.detail in _LIST_TEXT_DETAILS:
        return None
    return message_body(ms.text)


FINAL_BOX_DETAILS = frozenset({"dialog", "yes_no", "multichoice"})
"""Field boxes whose message an act may end on (``final_box``)."""


def final_box(ms: ModeState) -> tuple[str, str] | None:
    """(message, coarse mode) of the field box ``ms`` shows, printed to its end, or None (battle text, menus,
    a box still printing). The box an act ends on, which ``TextLog.finish`` leaves out (WP8.42)."""
    if ms.mode == BATTLE or ms.text_printing or ms.detail not in FINAL_BOX_DETAILS:
        return None
    text = box_text(ms)
    return (text, ms.mode) if text else None


def cursor_label(text: str | None) -> str | None:
    """The entry under the cursor, or None: the text after ``> `` up to the next column (two
    spaces) in a menu line. A menu laid out as a grid (``mode.grid``) has its cursor anywhere
    in a line that starts with two spaces."""
    if not text:
        return None
    for line in text.split("\n"):
        if line.startswith("> "):
            at = 0
        elif line.startswith("  ") and "  > " in line:
            at = line.index("  > ") + 2
        else:
            continue
        return line[at + 2:].split("  ")[0].strip()
    return None


def waiting_message(ms: ModeState) -> str | None:
    """The message of a box waiting for A or B, also on a menu screen (the bag's "Threw away"),
    or None. The same text ``TextLog`` collects with ``menu_messages`` on."""
    text = box_text(ms)
    if text is None and ms.idle and ms.waiting_for == ADVANCE_TEXT and ms.detail != "pokedex":
        text = message_body(ms.text)
    return text


# --- The stop policy (pure; unit-tested on synthetic readings) --------------------------------

@dataclass(frozen=True)
class View:
    """What the stop policy needs from one settled reading."""

    mode: ModeState
    map: tuple[int, int]
    pos: tuple[int, int]
    facing: str

    @classmethod
    def of(cls, facts: Facts) -> "View":
        s = facts.snapshot
        return cls(facts.mode_state, (s.map_group, s.map_num), (s.x, s.y), s.facing)


def decide(before: View, after: View, button: Button, *, printed: bool, changed: bool,
           slid: bool = False, pushed: bool = False) -> tuple[str | None, int]:
    """(stop event or None, the policy row that decided). See the table in the module doc.

    ``printed``: a message box was printed while this press settled. ``changed``: the
    screen's structure (main callbacks, functions of the active tasks) differs: something
    opened or closed. Used only for unreadable screens. ``slid``: the press stepped onto a spinning
    arrow (WP7.60), so a press that ends where it began was not blocked: the slide brought the player
    back. ``pushed``: the press pushed a boulder (WP7.61): the player stays where they were, and that is not
    a block."""
    if after.map != before.map:
        return MAP_CHANGED, 1
    if after.mode.mode != before.mode.mode:
        return MODE_CHANGED, 2
    kb, ka = kind(before.mode), kind(after.mode)
    if kb == FIELD and ka == FIELD:
        if button in DIRECTIONS and after.pos == before.pos and not slid and not pushed:
            return BLOCKED, 3
        return None, 4
    if printed and kb != SCREEN:
        kb = TEXT
    if ka == QUESTION:
        if kb == QUESTION and after.mode.detail == before.mode.detail \
                and message_body(after.mode.text) == message_body(before.mode.text) \
                and not _other_list(before.mode, after.mode, button):
            return None, 5
        return DIALOG_CHANGED, 6
    if kb == TEXT:
        return (None, 7) if ka == TEXT else (DIALOG_CHANGED, 8)
    if kb == QUESTION:
        if ka == MENU_KIND and button == Button.B and before.mode.detail in BACK_OUT_QUESTIONS:
            return None, 12
        return (None, 9) if ka == TEXT else (DIALOG_CHANGED, 10)
    if kb == MENU_KIND:
        if ka == MENU_KIND:
            if after.mode.detail == before.mode.detail:
                return None, 11
            if button == Button.B or (after.mode.detail == "pc_box" and before.mode.detail in BOX_SCREENS):
                return None, 12
            if before.mode.detail == "battle_action_menu" and after.mode.detail == "battle_move_menu":
                return None, 13
            return DIALOG_CHANGED, 14
        if ka == TEXT:
            return None, 15
        return DIALOG_CHANGED, 16
    # kb == SCREEN
    if ka == SCREEN:
        if button == Button.A and changed:
            return DIALOG_CHANGED, 18
        return None, 17
    return DIALOG_CHANGED, 19


# --- Control signature (for the quiet rule) ------------------------------------------------

class _Signature:
    """Reads the control signature described in the module docstring."""

    def __init__(self, bridge, profile):
        sym = profile.symbol
        self.b = bridge
        self.main = sym("gMain")
        self.tasks = sym("gTasks")
        self.printers = sym("sTextPrinters")
        self.fade = sym("gPaletteFade")
        self.ctx = sym("sGlobalScriptContext")
        self.ctx_status = sym("sGlobalScriptContextStatus")
        self.lock = sym("sLockFieldControls")
        self.menu_delay = sym("sScriptMenuDelay")
        self.menu = sym("sMenu_Menu")
        self.battle_comm = sym("gBattleCommunication")
        self.battle_instr = sym("gBattlescriptCurrInstr")

    def structure(self) -> tuple:
        """Which screen runs: the main callbacks and the functions of the active tasks."""
        raw = self.b.read_range(self.tasks, gmode.TASK_SIZE * gmode.NUM_TASKS)
        funcs = tuple(struct.unpack_from("<I", raw, i * gmode.TASK_SIZE + gmode.TASK_FUNC)[0]
                      for i in range(gmode.NUM_TASKS) if raw[i * gmode.TASK_SIZE + gmode.TASK_IS_ACTIVE])
        return self.b.read_range(self.main, 8), funcs

    def read(self, ms: ModeState) -> tuple:
        b = self.b
        raw = b.read_range(self.tasks, gmode.TASK_SIZE * gmode.NUM_TASKS)
        tasks = b"".join(raw[i * gmode.TASK_SIZE:(i + 1) * gmode.TASK_SIZE] for i in range(gmode.NUM_TASKS)
                         if raw[i * gmode.TASK_SIZE + gmode.TASK_IS_ACTIVE])
        pr = b.read_range(self.printers, gmode.PRINTER_SIZE * gmode.NUM_PRINTERS)
        printers = b"".join(pr[i * gmode.PRINTER_SIZE:i * gmode.PRINTER_SIZE + 4]
                            + pr[i * gmode.PRINTER_SIZE + gmode.PRINTER_ACTIVE:i * gmode.PRINTER_SIZE + gmode.PRINTER_STATE + 1]
                            for i in range(gmode.NUM_PRINTERS))
        return (
            b.read_range(self.main, 8), b.read_range(self.main + 0x438, 2),   # callbacks; u8 state, flags
            tasks, printers, b.read_range(self.fade, 12),                      # struct PaletteFadeControl
            b.read_range(self.ctx, 0x74), b.read8(self.ctx_status), b.read8(self.lock),   # struct ScriptContext
            b.read8(self.menu_delay), b.read_range(self.menu, 12),
            b.read_range(self.battle_comm, 8), b.read32(self.battle_instr),
            ms.detail, ms.text,
        )


def quiet_eligible(ms: ModeState) -> bool:
    """A never-idle screen on which the quiet rule may end a settle."""
    if ms.idle or ms.text_printing or ms.debug.get("lag") or ms.debug.get("fade"):
        return False
    if ms.detail in QUIET_DETAILS:
        return True
    return ms.detail == "cutscene" and ms.debug.get("script_status") == gmode.CONTEXT_WAITING


def coarse_picture(image) -> bytes:
    """The picture averaged over 16-pixel cells, 16 levels per channel: survives a bobbing
    sprite, not a moved cursor bar or a new box."""
    rgb = image.convert("RGB")
    small = rgb.resize((rgb.width // 16, rgb.height // 16), Image.Resampling.BOX)
    return bytes(v >> 4 for v in small.tobytes())


def _look(state_before, state_after, picture_before, picture_after) -> str:
    if state_before != state_after or coarse_picture(picture_before) != coarse_picture(picture_after):
        return "changed"
    if picture_before.tobytes() == picture_after.tobytes():
        return "same"
    return "unclear"


# --- Seen text ----------------------------------------------------------------------------

class TextLog:
    """Collects completed message boxes seen frame by frame (see the module docstring)."""

    def __init__(self, initial: ModeState | None = None, *, limit: int = MAX_SEEN_TEXTS,
                 menu_messages: bool = False, on_commit: Callable[[str, str], None] | None = None,
                 chars: int = MAX_SEEN_CHARS):
        self.limit = limit
        self.chars = chars
        """Characters kept of one text (``MAX_SEEN_CHARS``; ``MAX_INTRO_SEEN_CHARS`` in the new-game intro,
        whose pages of text run to 260)."""
        self.on_commit = on_commit
        """Called with (text, coarse mode) for each box completed (see "Text boxes as they go by")."""
        self.menu_messages = menu_messages
        """Also collect a readable message waiting for A/B on a menu screen (detail
        ``party_menu``, ``bag``, ...), which ``box_text`` leaves out: with auto-advance on, the
        model would otherwise never see it. It does not count in ``boxes``, so the stop
        policy reads the model's presses exactly as with it off."""
        self.last: str | None = self._text(initial) if initial is not None else None
        """The box being collected, with the lines it has scrolled out of sight."""
        self.shown: str | None = self.last
        """What the screen shows of ``last`` now (its end)."""
        self.known = len(self.last) if self.last else 0
        """How much of ``last`` was on screen before the act (the model has read it)."""
        self.last_mode = initial.mode if initial is not None else ""
        self.prev: str | None = self.last
        """The text of the latest box: the one on screen before the act until another box is kept, then the
        last one kept. A box equal to it is the same box read again with nothing between, and is not kept
        again (WP7.59); a box equal to an older one, with another box between, is kept."""
        self.done: list[str] = []
        self.modes: dict[str, str] = {}
        """Each text of ``done`` -> the coarse mode of the reading it was collected on (WP8.39: battle text is
        no clue)."""
        self.boxes = 0            # new boxes started; a press compares before/after
        self.dropped = 0
        # --- occurrences (WP8.52, stage 0 of the battle evidence feed) ---
        self.frame: int | None = None
        """The frame of the reading ``see`` is given (set by the executor before each ``see``)."""
        self.last_detail = initial.detail if initial is not None else ""
        """The mode detail of the last reading that showed ``last``."""
        self.occ: list[dict[str, Any]] = []
        """Every completed box in order, kept or not (see "Occurrences"): ``ordinal``, ``frame``, ``mode``,
        ``detail``, ``text`` (whole), ``kind`` (``start``, ``kept``, ``again``, ``end``), and ``done`` (its index in
        ``done``) for a kept one; ``finish`` adds ``delivered``."""
        if self.last:
            self.occ.append({"ordinal": 0, "frame": None, "mode": self.last_mode, "detail": self.last_detail,
                             "text": self.last, "kind": "start"})

    def _occur(self, text: str, kind: str, **more: Any) -> None:
        self.occ.append({"ordinal": len(self.occ), "frame": self.frame, "mode": self.last_mode,
                         "detail": self.last_detail, "text": text, "kind": kind, **more})

    def _text(self, ms: ModeState) -> str | None:
        t = box_text(ms)
        if t is None and self.menu_messages and ms.idle and ms.waiting_for == ADVANCE_TEXT \
                and ms.detail != "pokedex":
            t = message_body(ms.text)
        return t

    def see(self, ms: ModeState) -> None:
        t = self._text(ms)
        if t is None:
            return
        if self.shown is not None:
            if t.startswith(self.shown):          # the same box, printing on
                self.last = self.last[:len(self.last) - len(self.shown)] + t
                self.shown = t
                self.last_detail = ms.detail
                return
            tail = _scrolled(self.shown, t)
            if tail is not None and len(self.last) + len(t) - len(tail) <= self.chars:
                # The box scrolled up a line (0xFA) and goes on: the same box, not a new one.
                self.last += t[len(tail):]
                self.shown = t
                self.last_detail = ms.detail
                return
            self._commit(self._new_part())
        self.last, self.shown, self.known, self.last_mode = t, t, 0, ms.mode
        self.last_detail = ms.detail
        if box_text(ms) is not None:
            self.boxes += 1

    def _new_part(self, upto: int | None = None) -> str:
        """``last`` (up to ``upto``) without what was on screen before the act; when some of it
        was, from the last line seen then, so that the new lines read on from it."""
        last = self.last[:upto] if upto is not None else self.last
        if not self.known:
            return last.strip("\n")
        if not last[self.known:].strip():
            return ""
        return last[last.rfind("\n", 0, self.known) + 1:].strip("\n")

    def _commit(self, t: str) -> None:
        if not t:
            return
        if t == self.prev or t.startswith(gmode.BRAILLE_HEAD):
            self._occur(t, "again")       # the same box read again with nothing between (WP8.52: logged)
            return                        # WP2.30: or a Braille page gone by, which holds no words to keep
        self.prev = t
        self._occur(t, "kept", done=len(self.done))
        self.done.append(t[:self.chars])
        self.modes[t[:self.chars]] = self.last_mode
        if self.on_commit is not None:
            self.on_commit(t, self.last_mode)

    def flush(self, ms: ModeState) -> None:
        """Commit the box being collected when the screen ``ms`` no longer shows it (the player is free, a
        menu is up), so that ``done`` holds every text seen so far; ``see`` would commit it only when the
        next box came. The texts and their order are the same either way (WP7.49: texts paged before an item
        are counted where they were paged). A box still on screen stays, as ``finish`` leaves it out."""
        if self.last is None:
            return
        end = self._text(ms) or message_body(ms.text)
        if end is not None and end.startswith(self.shown):
            return
        self._commit(self._new_part())
        self.last = self.shown = None
        self.known = 0

    def finish(self, final: ModeState) -> tuple[str, ...]:
        """The seen texts, without the box still on screen at the end (a box that scrolled and is
        still on screen gives only the lines that scrolled out of sight)."""
        end = self._text(final)
        if end is None:     # a menu showing a message above its entries (the Mart's quantity box)
            end = message_body(final.text)
        on_screen = None
        if self.last is not None:
            if end is not None and end.startswith(self.shown):
                self._commit(self._new_part(len(self.last) - len(self.shown)))
                if not (self.known and len(self.last) <= self.known):
                    on_screen = self.shown      # a box new in this act, still on screen at the end
            else:
                self._commit(self._new_part())
        out = list(self.done)
        while out and end is not None and end.startswith(out[-1]):
            out.pop()       # the box still on screen, kept before it settled there (WP7.59: only the last)
        listed = len(out)
        if len(out) > self.limit:
            self.dropped = len(out) - self.limit
            out = out[-self.limit:]
        if on_screen is not None:
            self._occur(on_screen, "end")
        self._deliver(listed)
        return tuple(out)

    def _deliver(self, listed: int) -> None:
        """Fill each occurrence's ``delivered`` (see "Occurrences"): the index in the seen texts, ``dialog`` (on
        screen at the end, so in the next prompt's Dialog), ``start_boundary``, ``dedup`` or ``dropped_limit``."""
        first = max(0, listed - self.limit)
        for o in self.occ:
            kind = o["kind"]
            if kind == "start":
                o["delivered"] = "start_boundary"
            elif kind == "again":
                o["delivered"] = "dedup"
            elif kind == "end":
                o["delivered"] = "dialog"
            else:
                i = o.pop("done")
                o["delivered"] = ("dialog" if i >= listed else "dropped_limit" if i < first else i - first)

    def occurrences(self) -> list[dict[str, Any]]:
        """The occurrences of the act, ``delivered`` filled once ``finish`` ran."""
        return self.occ


def _scrolled(shown: str, now: str) -> str | None:
    """The lines of ``shown`` that ``now`` starts with when the box scrolled them up (its top
    lines went out of sight and printing goes on below), or None."""
    lines = shown.split("\n")
    for k in range(1, len(lines)):
        tail = "\n".join(lines[k:])
        if tail and now.startswith(tail) and (len(now) == len(tail) or now[len(tail)] == "\n"):
            return tail
    return None


# --- Settling ----------------------------------------------------------------------------

@dataclass(frozen=True)
class Settle:
    how: str
    """``idle`` (2 idle frames), ``quiet`` (the quiet rule), ``cap`` (gave up), ``already``."""
    frames: int
    mode: ModeState


@dataclass
class PressRecord:
    """One executed press, for the feedback line and the log."""

    index: int
    button: Button
    run: int                     # index of the requested Press this press came from
    before: Facts
    after: Facts
    settle: Settle
    printed: bool
    changed: bool                # the screen's structure changed (see decide)
    look: str                    # "same" (state and picture identical), "changed" (control state or
                                 # coarse picture changed) or "unclear" (only small picture changes)
    stop: str | None
    row: int
    auto: bool = False           # pressed by auto-advance, not by the model
    walk: int | None = None      # pressed by the walk with this number in the act (see "Walking")
    passed: frozenset[str] = frozenset()
    """Scenes that went by during the press and its settle, between the two settled readings
    (``PASSED_*``): a demonstration battle, a trainer who saw the player walking over."""
    off_edge: bool = False       # a direction press whose step led over the map's edge (read before it)
    sign: tuple[int, int] | None = None   # the sign this direction press read by walking into it
    back: bool = False           # this press entered a map the player left in this act or the two before
    choose: int | None = None    # pressed by the choose with this number in the act (see "Choosing from a menu")
    typing: int | None = None    # pressed by the type with this number in the act (see "Typing a name")
    slide: "SlideSeen | None" = None   # a field direction press that stepped onto a spinning arrow (WP7.60)
    push: "BoulderPush | None" = None  # a field direction press that pushed a boulder with Strength (WP7.61)
    roll: tuple[tuple[int, int], tuple[int, int]] | None = None
    """(the tile the press itself reached, where the player came to rest) when a Cycling Road slope carried
    the bicycle on after the press (``Executor._slope_roll``; WP7.61)."""
    ledge: bool | None = None
    """A field direction press whose player object went over a ledge tile (``Executor._over_ledge``; WP7.61):
    True for a ledge jump, False for a press that went over no ledge, None when its tiles were not read."""
    fell: tuple[str, tuple[int, int]] | None = None
    """("ice" or "hole", the tile) of a press onto cracked ice or a hole that dropped the player to another map
    (``Executor._probe_trail``; WP7.78)."""
    ride: "SlopeRide | None" = None
    """A press of the bicycle on or onto a Cycling Road slope (see "Riding the slope"; WP7.63)."""
    pad: tuple[tuple[int, int], tuple[int, int]] | None = None
    """A field direction press onto a warp pad of this same map: (the pad, the tile it put the player on) (WP7.64)."""
    spoke: str | None = None
    """"person (Jigglypuff) at (2,2)": who an A press in the field started a script of whose message closed by itself
    before the press had settled, so no reading between showed a dialog (``Executor._probe_spoke``; item 123)."""


@dataclass(frozen=True)
class SlopeRide:
    """What one press did on a Cycling Road slope (see "Riding the slope"; WP7.63)."""
    button: Button
    start: tuple[int, int]
    reached: tuple[int, int]
    """Where the press itself took the bike: the last tile it entered while the button was held."""
    end: tuple[int, int]
    """Where it was when the press's reading was taken: ``reached`` while the pad stays held, else where it came
    to rest."""
    stop: str
    """Why the hold ended: ``level`` (UP reached ground that is not a slope), ``blocked`` (it could go no further
    that way), ``moved`` (LEFT or RIGHT went its tile), ``interrupted`` (the field was no longer free: a battle, a
    trainer, a message), ``cap``, or ``down`` (DOWN, which rolls)."""
    kept: bool = False
    """The pad was left held for the next press of the run, so the bike did not roll."""
    entered: tuple[int, int] | None = None
    """The press crossed into another map: the first tile there (the slope may have carried the bike on from it)."""

    def to_json(self) -> dict[str, Any]:
        out = {"button": self.button.value, "start": list(self.start), "reached": list(self.reached),
               "end": list(self.end), "stop": self.stop, "kept": self.kept}
        if self.entered is not None:
            out["entered"] = list(self.entered)
        return out


@dataclass
class WalkRun:
    """One ``walk_to`` of an act: what was planned and how it ended (see "Walking")."""

    number: int                  # walks before it in this act
    run: int                     # index of the requested item
    target: tuple[int, int]
    start: tuple[int, int] | None = None
    kind: str | None = None      # the route's kind: arrive, beside, across, warp
    ended: str = ""              # see WALK_ENDINGS
    event: str | None = None     # the stop event that ended it, if any
    steps: int = 0               # presses that took the player on (a ledge jump is one)
    planned: int = 0             # steps + what was left of the plan when it ended
    replans: int = 0
    waited: int = 0              # frames let pass for people who walk about to step off the only way (item 135)
    stand: tuple[int, int] | None = None
    face: str | None = None
    end: tuple[int, int] | None = None   # where the player stood when it ended
    facing: str | None = None            # and facing which way
    reason: str | None = None            # why the player was not free to walk
    blocked_note: str | None = None      # what stood in the way of the last move that failed (see "Blocked note")
    paths: list[str] = field(default_factory=list)   # each plan, as direction letters
    unreadable: int = 0
    records: list[PressRecord] = field(default_factory=list)
    why: Any = None                      # pathfind.NoWay when no way was found from the start
    solid: bool = False                  # ... and the target is ground nobody can stand on (``pathfind.solid``, item 119)
    jumps: frozenset[tuple[int, int]] | None = None   # a detour: the only tiles a ledge may be jumped from
    max_steps: int = pathfind.MAX_WALK_STEPS          # steps before the walk ends ``cap``
    size: tuple[int, int] | None = None   # off_map: the current place's width and height
    elsewhere: str | None = None          # off_map: what the memory holds at the target in other places
    stops: tuple[tuple[int, int], ...] = ()   # the memory's stops in force on this map (see "Stops and people off the screen")
    unloaded: int = 0                     # objects of the map not loaded when the walk was first planned
    avoided: str | None = None            # which try of pathfind.plan_avoiding found the last plan
    over_stop: tuple[int, int] | None = None   # a stop the walk's plan crossed, none avoiding it being found
    over_stop_words: str | None = None    # what stopped the player there, as the memory says it (at plan time)
    plain: bool = False                   # plans avoid nothing (a detour whose avoiding way was over its cap)
    place: str | None = None              # the location label where the walk began (WP7.21: "already at ... in X")
    underfoot: str | None = None          # a walk_to the tile already stood on: what that tile is (WP8.59)
    target_note: str | None = None        # a walk_to that ended beside its target: what that tile is (WP7.21)
    moved: tuple[int, int] | None = None  # the person walked to moved off the target: where to (WP2.17)
    lost: tuple[int, int] | None = None   # ... and moved on to this tile, where no way beside them was found
    moves: str | None = None              # ... and how their movement type moves them ("walks left and right", WP7.76)
    gone: bool = False                    # ... and they are no longer on the map
    warp: str | None = None               # a warp walk: what the target is ("door", "entrance", "exit"; WP2.17)
    ledges: list[tuple[int, int, str]] = field(default_factory=list)   # ledges jumped: (x, y, direction) (WP7.34)
    ledge_place: str | None = None        # the place those ledges are in (WP7.78)
    slides: list["SlideSeen"] = field(default_factory=list)   # spinning arrows that slid the player (WP7.60)
    rides: int = 0                        # presses made on a Cycling Road slope (WP7.63)
    part: str | None = None               # no_way: the target's part of this place and how it is reached (WP7.47)
    surf: tuple[int, int] | None = None   # the way on needs Surf: the water tile faced at the end (WP7.64)
    pads: list[tuple[tuple[int, int], tuple[int, int]]] = field(default_factory=list)
    """Warp pads of this map stepped onto: (the pad, the tile the game moved the player to) (WP7.64)."""
    closed: list[tuple[int, int]] = field(default_factory=list)
    """Tiles this walk's plans keep off at every level (WP7.69): for a way around, the tile the blocked press failed
    to enter; for any walk, a tile a step of it failed to enter with nobody there to explain it (the planner took
    it for open). Before, the plan went through it again on every replan and the walk took no step."""

    @property
    def aim(self) -> tuple[int, int]:
        """The tile the walk heads for: the target, or where the person walked to has moved."""
        return self.moved if self.moved is not None else self.target

    def to_json(self) -> dict[str, Any]:
        out = {
            "target": None if self.target is None else list(self.target), "start": None if self.start is None else list(self.start),
            "kind": self.kind, "ended": self.ended, "event": self.event, "steps": self.steps,
            "planned": self.planned, "replans": self.replans, "paths": list(self.paths),
            "stand": None if self.stand is None else list(self.stand), "face": self.face,
            "end": None if self.end is None else list(self.end), "facing": self.facing,
            "presses": len(self.records),
        }
        if self.stops or self.unloaded:
            out["avoid"] = {"stops": [list(t) for t in self.stops], "unloaded": self.unloaded, "plan": self.avoided}
        if self.waited:
            out["waited"] = self.waited
        if self.over_stop is not None:
            out["over_stop"] = list(self.over_stop)
        if self.why is not None:
            out["why"] = self.why.reason
            out["near"] = None if self.why.near is None else list(self.why.near)
            if self.why.on_target:
                out["on_target"] = True
            if len(self.why.blockers) > 1:
                out["blockers"] = [list(t) for t in self.why.blockers]
        if self.size is not None:
            out["size"] = list(self.size)
        if self.moved is not None:
            out["moved"] = list(self.moved)
        if self.lost is not None:
            out["lost"] = list(self.lost)
        if self.gone:
            out["gone"] = True
        if self.ledges:
            out["ledges"] = [list(t) for t in self.ledges]
        if self.slides:
            out["slides"] = [sl.to_json() for sl in self.slides]
        if self.rides:
            out["rides"] = self.rides
        if self.part is not None:
            out["part"] = self.part
        if self.surf is not None:
            out["surf"] = list(self.surf)
        if self.pads:
            out["pads"] = [[list(a), list(b)] for a, b in self.pads]
        if self.closed:
            out["closed"] = [list(t) for t in self.closed]
        if self.elsewhere is not None and self.ended == "no_way":
            out["elsewhere"] = self.elsewhere
        return out


@dataclass
class DetourRun(WalkRun):
    """A way around a blocked run of the model's direction presses (``walk_around``; see "Walking
    around"). ``target`` is where the whole run would have ended; ``ended`` is ``refused`` when no
    way around was walked (``refusal`` says why)."""

    run_presses: int = 0                 # presses in the leading run
    blocked_press: int = 0               # which of them was blocked (0-based)
    sign: tuple[int, int] | None = None  # the press walked into this sign, read before (WP7.22), instead of being blocked
    blocked_at: tuple[int, int] | None = None   # where the player stood when it was blocked
    refusal: str | None = None           # last_press, not_free, other_map, counter, leaves_map, end_not_standable, no_way, cap, dark (WP7.62),
                                         # boulder, end_blocked (WP7.69)
    cap: int = 0
    way: int | None = None               # steps of the way around that was found (also when over the cap)
    end_class: str | None = None         # end_not_standable: the end tile's class (tilemap symbols), "P" for someone
    end_object: tuple[str, str] | None = None   # what stands on the end tile (tilemap.object_at), when someone or something does
    over_ledge: bool = False             # no_way: a plain plan gets there, over a ledge the run would not jump
    mover: str | None = None             # no_way: who, walking about, closes the way now (WP7.76)
    edge: tuple[int, int, str] | None = None   # leaves_map: the nearest edge tile a walk reaches that crosses the side
                                         # the run aimed past, and that side (the app's first game, item 6)

    def to_json(self) -> dict[str, Any]:
        out = super().to_json()
        out.update({
            "run_presses": self.run_presses, "blocked_press": self.blocked_press,
            "blocked_at": None if self.blocked_at is None else list(self.blocked_at),
            "refusal": self.refusal, "cap": self.cap, "way": self.way,
            "jumps": sorted(list(t) for t in self.jumps or ()),
        })
        if self.sign is not None:
            out["sign"] = list(self.sign)
        if self.end_class is not None:
            out["end_class"] = self.end_class
        if self.end_object is not None:
            out["end_object"] = list(self.end_object)
        if self.over_ledge:
            out["over_ledge"] = True
        if self.mover:
            out["mover"] = self.mover
        return out


@dataclass
class GoRun(WalkRun):
    """One ``go_to`` of an act (see "Going to a place"). ``target`` is the exit tile walked to
    (None until one is chosen); the rest says what the name meant and where the walk got."""

    place: str = ""                      # the name as the model sent it; _walk later sets it to the start location
    sent: str = ""                       # the name as the model sent it, kept (``place`` is overwritten by _walk)
    by_surf: bool = False                # no way on foot to the exit, one with Surf: the walk goes to the shore (WP7.64)
    outcome: str | None = None           # places.Resolution.outcome, or "no_places"
    goal: str | None = None              # the full name of the place meant
    names: list[str] = field(default_factory=list)       # suggestions or candidates for a refusal
    more: int = 0                        # names left out of ``names`` (places.Resolution.more)
    note: str = ""                       # places.Resolution.note: the other parts of a map sent by its plain name
    signs: list[tuple[str, int, int, str]] = field(default_factory=list)   # unknown: signs read with the name
    link: Any = None                     # the places.Link taken (or the first one tried)
    toward: str | None = None            # the full name of the map the link leads to
    short: Any = None                    # names as the explored text of the start place shows them
    entered: str | None = None           # the full name of the map entered, if the walk went through
    reached: bool = False                # the player is in the place now
    next_up: tuple[int, str] | None = None   # after entering: (exits still to go, the next map's name)
    route_why: str = ""                  # no_route: places.Resolution.why (WP7.76)

    def to_json(self) -> dict[str, Any]:
        out = super().to_json()
        out.update({
            "go_to": self.sent or self.place, "outcome": self.outcome, "goal": self.goal,
            "exit": None if self.link is None else self.link.label, "toward": self.toward,
            "entered": self.entered, "reached": self.reached,
            "next": None if self.next_up is None else list(self.next_up),
        })
        if self.names:
            out["names"] = list(self.names)
        if self.more:
            out["more"] = self.more
        if self.note:
            out["note"] = self.note
        if self.signs:
            out["signs"] = [list(s) for s in self.signs]
        return out


@dataclass
class ExploreRun(WalkRun):
    """One ``explore`` of an act (see "Exploring"). ``target`` is the tile walked to (None until the
    exploration target is known); ``ended`` is also ``unavailable`` (not offered on this turn, or one
    explore of the act already walked), ``no_target`` or ``not_free``, each with nothing pressed."""

    again: bool = False                  # unavailable because an explore earlier in the act walked
    target_text: str | None = None       # the target's line, as the explore_target line says it
    target_kind: str | None = None       # explore.Target.kind: exit, side, ground, elsewhere
    press: str | None = None             # exit and elsewhere: the direction pressed from the tile to go through
    edge: bool = False                   # ... and that press crosses the map's edge
    through: bool = False                # the press through the exit was made (after a walk that got to its tile)
    walk_words: str | None = None        # the walk to the tile, said before the press through (None: no step)
    entered: str | None = None           # the place entered, when the act went through an exit

    def to_json(self) -> dict[str, Any]:
        out = super().to_json()
        out.update({"explore": True, "target_text": self.target_text, "target_kind": self.target_kind,
                    "press": self.press, "entered": self.entered})
        if self.again:
            out["again"] = True
        return out

    def summary(self) -> dict[str, Any]:
        """``ActResult.explore``: what the core reads (``used``, ``outcome``, ``target``, ``kind``) and more."""
        return {"used": bool(self.records), "outcome": self.ended, "target": self.target_text,
                "kind": self.target_kind, "tile": None if self.target is None else list(self.target),
                "press": self.press, "steps": self.steps, "event": self.event, "entered": self.entered,
                "end": None if self.end is None else list(self.end), "again": self.again}


@dataclass
class _TestLeg(WalkRun):
    """One walk of a claim's test (see "Testing a claim"): to the tile of an exit it goes through, or to the
    final tile in the place it tests. Its own type so that what a plain ``walk_to`` alone does (following a
    person who moves, the note on a tile that cannot be stood on) is left out."""

    exit_label: str | None = None        # the exit it goes through ("door (26,26)"), None for the final walk
    entered: str | None = None           # the place it entered
    approach: bool = False               # the final walk to an exit: to the tile it is used from, never through
                                         # it (an exit mat's or side stairs' plan ends with the press that warps)


@dataclass
class ClaimTestRun:
    """One ``test`` of an act (see "Testing a claim"): its legs and how it ended."""

    run: int                             # index of the requested item
    spec: dict[str, Any] | None = None   # the open offer's target (the adapter's data), None: none open
    legs: list[_TestLeg] = field(default_factory=list)
    ended: str = ""                      # unavailable, again, not_free, arrived, seen, stopped, blocked, no_way, cap,
                                         # moved_off
    event: str | None = None
    reason: str | None = None            # not_free: why
    start: tuple[int, int] | None = None
    place: str | None = None             # where it began
    seen_before: int | None = None       # tiles of the target's map the memory had seen when it began
    seen_after: int | None = None
    battle: bool = False                 # it was stopped by a battle

    @property
    def used(self) -> bool:
        return any(leg.records for leg in self.legs)

    @property
    def steps(self) -> int:
        return sum(leg.steps for leg in self.legs)

    def thing(self) -> str:
        """What it walked toward, in the offer's words: "the west side of Mt. Moon - 1F", "the door at (6,7) in X"."""
        s = self.spec or {}
        if s.get("kind") == "side":
            return f"the {s.get('words')} side of {s.get('place')}"
        return f"{s.get('words')} in {s.get('place')}"

    @property
    def baseline(self) -> int:
        """Tiles of the target's map seen when the offer was made (``spec["seen"]``), else when this test began:
        new ground is judged against it, over every test of the same offer."""
        seen = (self.spec or {}).get("seen")
        return seen if isinstance(seen, int) and not isinstance(seen, bool) else (self.seen_before or 0)

    def verdict(self) -> str | None:
        """What the walk showed, as words the core puts after "Tested on turn N: ", or None (nothing was
        tried: not offered, not free)."""
        if self.ended in ("unavailable", "again", "not_free", ""):
            return None
        new = (self.seen_after or 0) > self.baseline
        if self.ended == "seen" and not self.used:
            if new:     # an earlier test of the same offer, stopped on the way, brought it into view
                return f"you reached {self.thing()} and saw new ground there."
            return f"{self.thing()} had already been examined when the test began, so nothing was walked."
        if self.ended in ("arrived", "seen"):
            return (f"you reached {self.thing()} and saw new ground there." if new
                    else f"you reached {self.thing()}; nothing new was on screen there.")
        if self.ended == "stopped":
            what = "a battle" if self.battle else "a message"
            tail = f"the walk was stopped by {what} before reaching it"
        elif self.ended == "blocked":
            tail = "the walk was blocked before reaching it"
        elif self.ended in ("cap", "exits"):
            tail = "the walk ended before reaching it: it was too long for one turn"
        else:
            tail = "no way to it was found" + (" from where the walk had got to" if self.used else "")
        return tail + (" (new ground came on screen on the way)." if new else ".")

    @property
    def done(self) -> bool:
        """It got as far as a test can (it arrived, found it examined, found no way, was blocked): the offer is
        closed. A test stopped on the way (a battle, a message) or cut by its length is not."""
        return self.ended in ("arrived", "seen", "no_way", "blocked", "moved_off")

    def summary(self) -> dict[str, Any]:
        """``ActResult.claim_test``: what the core reads (``used``, ``done``, ``outcome``, ``verdict``) and more."""
        return {"used": self.used, "done": self.done, "outcome": self.ended, "verdict": self.verdict(),
                "event": self.event,
                "target": None if self.spec is None else dict(self.spec), "steps": self.steps,
                "entered": [leg.entered for leg in self.legs if leg.entered],
                "seen_before": self.seen_before, "seen_after": self.seen_after,
                "end": None if not self.legs or self.legs[-1].end is None else list(self.legs[-1].end)}

    def to_json(self) -> dict[str, Any]:
        return {**self.summary(), "legs": [{**leg.to_json(), "exit": leg.exit_label, "entered": leg.entered}
                                           for leg in self.legs]}


@dataclass
class ChooseRun:
    """One ``choose`` of an act (see "Choosing from a menu"): what the name meant and how it ended."""

    number: int                  # chooses before it in this act
    run: int                     # index of the requested item
    name: str                    # the name as the model sent it
    ended: str = ""              # see CHOOSE_ENDINGS
    detail: str | None = None    # the mode detail of the menu it chose from
    label: str | None = None     # the entry meant
    line: str | None = None      # ... as the menu lists it (with its quantity, PP, ...)
    outcome: str | None = None   # refused: "unknown" or "ambiguous"
    names: list[str] = field(default_factory=list)   # refused: the entries on offer, or those it could mean
    reason: str | None = None    # no_menu: why no menu could be chosen from
    pocket: str | None = None    # the bag pocket opened for it, when it was in another one
    event: str | None = None     # the stop event of the last press
    moves: list[str] = field(default_factory=list)   # the cursor and pocket moves pressed, in order
    records: list[PressRecord] = field(default_factory=list)
    unreadable: int = 0
    went_on: str | None = None   # the A stopped by the policy table, and the next choose ran anyway: its row
    held: str | None = None      # the next choose did not run because a yes/no question came up ("yes_no")
    cut: int = 0                 # items of the reply left unrun after this choose's stop event
    cut_first: Any = None        # ... the first of them as sent (a ``Button`` or a walk), for ``_cut_sentence``
    encore: str | None = None    # FIGHT under Encore: the move it used at once; a move choose it took: that move
    first: tuple[str, str] | None = None   # refused at the battle menu: (what the name is, the entry to choose first)

    def to_json(self) -> dict[str, Any]:
        out = {"choose": self.name, "ended": self.ended, "detail": self.detail, "label": self.label,
               "event": self.event, "moves": list(self.moves), "presses": len(self.records)}
        for key in ("outcome", "reason", "pocket", "went_on", "held", "encore"):
            if getattr(self, key) is not None:
                out[key] = getattr(self, key)
        if self.names:
            out["names"] = list(self.names)
        if self.cut:
            out["cut"] = self.cut
        return out


@dataclass
class TurnRun:
    """One ``turn`` of an act (see "Turning in place")."""

    run: int                     # index of the requested item
    direction: Button
    ended: str = ""              # turned, already, not_free, bicycle, cycling_road, surfing, door, mat, moved or stopped
    record: PressRecord | None = None

    def to_json(self) -> dict[str, Any]:
        return {"turn": self.direction.value, "ended": self.ended, "event": self.record.stop if self.record else None}


@dataclass
class TypeRun:
    """One ``type`` of an act (see "Typing a name"): what was typed and the name the game then held."""

    number: int                  # types before it in this act
    run: int                     # index of the requested item
    text: str                    # the name as the model sent it (flattened)
    ended: str = ""              # see TYPE_ENDINGS
    reason: str | None = None    # no_screen: why; refused: "too_long" or "letters"; stuck: what did not happen
    title: str | None = None     # the screen's title (YOUR NAME?, RIVAL's NAME?, PIDGEY's nickname?)
    most: int | None = None      # the most letters the screen takes
    missing: list[str] = field(default_factory=list)   # refused: the letters its keyboard lacks
    allowed: str | None = None   # refused: the letters it has, in words
    cleared: str = ""            # what was typed before and deleted first
    typed: str = ""              # what was typed
    name: str | None = None      # the name on the screen when OK was pressed
    result: str | None = None    # the name the game held after the screen closed, read from RAM
    template: int | None = None  # NAMING_SCREEN_*
    event: str | None = None
    moves: list[str] = field(default_factory=list)   # every press, in order
    records: list[PressRecord] = field(default_factory=list)
    unreadable: int = 0

    def to_json(self) -> dict[str, Any]:
        out = {"type": self.text, "ended": self.ended, "title": self.title, "most": self.most, "typed": self.typed,
               "name": self.name, "result": self.result, "template": self.template, "event": self.event,
               "moves": list(self.moves), "presses": len(self.records)}
        for key in ("reason", "allowed"):
            if getattr(self, key) is not None:
                out[key] = getattr(self, key)
        if self.cleared:
            out["cleared"] = self.cleared
        if self.missing:
            out["missing"] = list(self.missing)
        return out


@dataclass
class PagedRun:
    """Plain text auto-advance paged in the middle of an act, before an item that cannot run while text is
    up (see "Text paged before an item"; WP7.49)."""

    item: int                    # index (in the act's presses) of the item it was paged for
    at: int                      # how many of the act's own press records came before it
    records: list[PressRecord] = field(default_factory=list)
    ended: str = ""              # auto_stop's reason it stopped (``free``, ``menu``, ``question``, ...)
    detail: str | None = None    # the mode detail of the screen it stopped at
    boxes: int = 0               # texts of ``seen_text`` it counts (those listed since the last count)
    ways: list[str] | None = None    # for ``sign_again``: the presses that lead off the slope's lane (WP7.82)

    def to_json(self) -> dict[str, Any]:
        return {"item": self.item, "presses": len(self.records), "boxes": self.boxes, "ended": self.ended,
                "detail": self.detail, "on": [r.before.mode_state.detail for r in self.records]}


#: How a type can end (``TypeRun.ended``): ``typed`` (OK was pressed on the name), ``no_screen`` (no
#: naming screen ready), ``refused`` (the screen cannot take the text: nothing pressed), ``stuck`` (the
#: keyboard did not do what a press should have done: nothing was confirmed), ``stopped`` (the screen
#: went away while typing).
TYPE_ENDINGS = ("typed", "no_screen", "refused", "stuck", "stopped")


#: How a choose can end (``ChooseRun.ended``): ``chosen`` (A was pressed on the entry), ``no_menu``
#: (no menu to choose from is on screen), ``refused`` (the name matches no entry, or several),
#: ``stuck`` (the cursor did not get to the entry), ``stopped`` (a stop event while moving to it),
#: ``encore`` (a move named right after FIGHT, which under Encore used its move at once: nothing to
#: press, WP7.36), ``pocket`` (the name was a bag pocket's, and the bag now shows it: no A, WP7.41),
#: ``struggle`` (a move named right after FIGHT with no PP left in any move: FIGHT used Struggle at once, WP7.66).
CHOOSE_ENDINGS = ("chosen", "no_menu", "refused", "stuck", "stopped", "encore", "pocket", "struggle")


def normal_name(text: str) -> str:
    """A label or a name as ``match_choice`` compares them: no accents, no case, one space."""
    text = unicodedata.normalize("NFKD", text)
    return " ".join("".join(c for c in text if not unicodedata.combining(c)).casefold().split())


def pocket_named(menu: Menu, name: str) -> int | None:
    """The bag pocket ``name`` names, as an index into ``menu.pockets``, or None: the pocket's name as
    the bag shows it, ignoring case and accents, with or without a trailing "pocket" ("POKé BALLS",
    "poke balls pocket", "Key Items"). Never when the name is also an entry's whole label or line, which
    a choose keeps meaning; "POKé BALL" stays the item. Only a bag whose LEFT and RIGHT change the
    pocket has ``pockets``."""
    if not menu.pockets:
        return None
    n = normal_name(name)
    if n.endswith(" pocket"):
        n = n[:-len(" pocket")].rstrip()
    if not n or any(normal_name(c.label) == n or normal_name(c.line) == n for c in menu.choices):
        return None
    found = [i for i, p in enumerate(menu.pockets) if normal_name(p) == n]
    return found[0] if len(found) == 1 else None


def match_choice(choices: Sequence[Choice], name: str) -> tuple[str, list[int]]:
    """Which entries ``name`` means: ``("found", [i])``, ``("ambiguous", [i, j, ...])`` or
    ``("unknown", [])``. In order, the first rule that finds any: the whole line as the menu lists
    it ("POTION x5"), the label ("tackle", "Poke Ball"), a label that starts with the name, a line that
    starts with it as whole words ("DIGLETT Lv15" for "DIGLETT Lv15 HP 32/32", WP7.66: Luna sent it six times on
    a party list of two Digletts and was told it was no entry), a label that holds it. Several entries that read
    the same (two stacks of one item) are one. YES and NO are only ever whole labels, and one or two letters are
    never looked for inside one (WP2.30: "NO" picked VENONAT on the PC's box screen). Entries that give their own
    ``names`` (a Pokédex list, WP7.84) are meant only by one of those or by their whole label or line."""
    n = normal_name(name)
    if not n:
        return "unknown", []
    if any(c.names is not None for c in choices):
        found = [i for i, c in enumerate(choices) if c.names
                 and n in (normal_name(c.label), normal_name(c.line), *map(normal_name, c.names))]
        return ("found", found[:1]) if found else ("unknown", [])
    labels = [normal_name(c.label) for c in choices]
    lines = [normal_name(c.line) for c in choices]
    if n in ("yes", "no") and n not in labels:
        return "unknown", []
    for test in (lambda i: lines[i] == n, lambda i: labels[i] == n, lambda i: labels[i].startswith(n),
                 lambda i: lines[i].startswith(n + " "), lambda i: len(n) > 2 and n in labels[i]):
        found = [i for i in range(len(choices)) if test(i)]
        if found:
            if len({lines[i] for i in found}) > 1:
                return "ambiguous", found
            return "found", found[:1]
    return "unknown", []


#: How a walk can end (``WalkRun.ended``). A ``GoRun`` also ends ``refused`` (the name could not
#: be used: see ``GoRun.outcome``).
WALK_ENDINGS = ("arrived", "stopped", "blocked", "no_way", "off_map", "not_free", "cap", "moved_off", "refused", "gone",
                "dark", "surf")

#: The items that cannot run while plain text is up, so that auto-advance pages it before them (WP7.49).
_PAGED_FOR = (WalkTo, GoTo, Explore, Choose, TypeName, ClaimTest)

#: What a warp walk's target is called in its phrase (WP2.17: "and went through it into X").
_WARP_WORDS = {DOOR: "door", STEP_WARP: "entrance", PRESS_WARP: "exit"}

_BUTTON_OF = {"up": Button.UP, "down": Button.DOWN, "left": Button.LEFT, "right": Button.RIGHT}


def auto_stop(ms: ModeState, how: str, cleared: bool) -> str | None:
    """Why auto-advance must not press A on this settled screen, or None when it is plain
    text (see "Auto-advancing text" in the module docstring). ``how`` is how the screen
    settled; ``cleared`` is False when the facts still advised a re-read."""
    if how in ("quiet", "cap"):
        return how
    if not cleared:
        return "unreadable"
    if ms.detail in ENDING_DETAILS:
        return ms.detail             # WP7.88: A there ends the Hall of Fame or the credits, the model's to press
    k = kind(ms)
    if k == FIELD:
        return "free"
    if k == TEXT and ms.idle and ms.waiting_for == ADVANCE_TEXT and ms.detail != "unknown":
        if ms.debug.get("braille"):
            return "braille"         # WP2.30: the dots are only in the picture, so a page is left for the player to see
        return None if ms.text is not None else "unread"
    return {QUESTION: "question", MENU_KIND: "menu"}.get(k, "screen")


class Executor:
    """Runs presses against a bridge. Holds only one piece of state: whether the emulator
    sits exactly where the last settle ended (so the next settle costs nothing)."""

    def __init__(self, bridge, profile, *, cap: int = SETTLE_CAP):
        self.bridge = bridge
        self.profile = profile
        self.cap = cap
        self.settled = False
        self.last_settle: Settle | None = None
        self._sig = _Signature(bridge, profile)
        self.on_text_box: Callable[[dict[str, Any]], None] | None = None
        """Told about each text box as it goes by; see "Text boxes as they go by"."""
        self.places: "PlaceGuide | None" = None
        """The places known by name, for ``go_to`` (the adapter sets it over its exploration
        memory; see "Going to a place"). None: every go_to is refused."""
        self.person_names: "Callable[[], dict[int, str]] | None" = None
        """Local id -> a trainer's name for the people of the player's map (the adapter sets it over its
        exploration memory, ``Explorer.names``; WP7.44), for the notes on the map. None: no names."""
        self.explore_target: "Callable[[Facts], Any] | None" = None
        """The exploration target for an ``Explore`` (the adapter sets it: given the settled facts the
        explore starts from, it returns an ``explore.Target`` or None; see "Exploring"). None: every
        explore finds no target."""
        self.claim_test_step: "Callable[[Facts, dict], tuple[str, Any]] | None" = None
        """The next leg of a claim's test (the adapter sets it: given the settled facts and the offer's
        target, ``claimtest.step``'s answer; see "Testing a claim"). None: every test finds no way."""
        self._box_on_screen: str | None = None   # the box an act ended on (reported), until the next press
        self._talk_mode: str | None = None       # the coarse mode of the conversation going on; None once free
        self._reported: set[str] | None = None   # boxes reported in the act running now
        self.last_occurrences: list[dict[str, Any]] = []
        """Every completed box of the last act in order, with what reached the model (``TextLog.occ``, WP8.52)."""
        self.repeat_note: tuple[str, tuple[int, int]] | None = None
        """The repeat count sentence of the last act's way-back note ("You have gone through the
        door between X and Y 6 times...") and the tile of that exit, or None when the act gave none (WP7.15: the
        adapter's departure note names the same door)."""
        self._passed: set[str] = set()           # PASSED_* seen since the last press began
        self._hold_for: int | None = None        # frames the next press is held, when not the profile's (a turn)
        self.last_text_modes: dict[str, str] = {}
        """The last act's seen texts -> the coarse mode each was collected on (``TextLog.modes``; WP8.39)."""
        self.last_final_box: tuple[str, str] | None = None
        """(text, coarse mode) of the field box (a dialog, yes/no or multichoice message) the last act ended
        on, which ``TextLog.finish`` leaves out of the seen texts; None when it ended on none (WP8.42: with
        auto-advance off a one-box conversation is never in any act's seen texts)."""
        self._turn_at_press: int | None = None    # gBattleResults.battleTurnCounter when the last press began
        self._foe_frame: tuple[int, bytes, bool] | None = None
        """(frame, gBattlerPartyIndexes, a foe trainer's item script running) at the last battle frame read (WP7.68)."""
        self._run_tries_at_press: int | None = None   # gBattleStruct->runTries then, None outside battle (WP2.22)
        self._trail: list[tuple[tuple[int, int], int]] | None = None   # tiles a field direction press went over (WP7.60)
        self._fell: tuple[str, tuple[int, int]] | None = None   # cracked ice or a hole on the last trail (WP7.78)
        self._trail_at = 0                        # the player object's address while ``_trail`` is kept
        self._last_trail: tuple[tuple[int, int], ...] | None = None   # the tiles of the last press's trail (WP7.61)
        self._biking = False                      # the last field direction press began on the bicycle (WP7.61)
        self._kept: Button | None = None          # a slope press left this button held for the next (WP7.63)
        self._keep_next = False                   # the next press may keep its button held on a slope (WP7.63)
        self._ride: tuple[Button, tuple[int, int], tuple[int, int], str] | None = None
        """(button, start, reached, stop) of the last press made on a Cycling Road slope (WP7.63)."""
        self._push: tuple[int, int, tuple[int, int], Button] | None = None
        """(object index, localId, tile, button) of a boulder in front of a field direction press (WP7.61)."""
        self._item_in_use = 0                     # gSpecialVar_ItemId at the last settle of this act it was set at
        self._acts = 0                            # acts run, for "the place you just left"
        self._left: dict[tuple[tuple[int, int], str | None], tuple[int, tuple[int, int]]] = {}
        """(map (group, number), part word) -> (the act that left it last, the tile left from)."""
        self._end: tuple[int, int, int, int] | None = None   # (group, number, x, y) where the last act ended
        self._spoke: tuple[int, tuple[int, int]] | None = None
        """While an A pressed free in the field settles: (localId, tile) of the object a script ran for; (-1, ...) while
        none was seen yet; None for every other press (item 123)."""
        self._spoke_texts: list[str] = []
        """The boxes that came up during that press."""
        self.on_spoke: Callable[[int, tuple[int, int], str], str | None] | None = None
        """Called with the object's local id, its tile and the text of a message that closed by itself; returns who it
        is in words (item 123; set by the adapter)."""
        self.on_push: Callable[[BoulderPush, int], None] | None = None
        """Called with each push of a boulder and the boulder's local id, after the reading that follows the press
        (WP8.60; set by the adapter)."""
        self.ground = GroundWatch(bridge, profile)
        """The current map's blocks around each act, for "The ground changed here" and "Since you were last
        here" (WP7.65); the adapter gives it the exploration memory's record of each map (``memory``)."""

    def forget_text_boxes(self) -> None:
        """A state was loaded: no box has been reported and no conversation is going on; no place
        was just left (see "Feedback line")."""
        self._box_on_screen = self._talk_mode = None
        self._left, self._end = {}, None
        self.ground.forget()

    # -- reading -------------------------------------------------------------------

    def mode(self) -> ModeState:
        return read_mode(self.bridge, self.profile)

    def facts(self) -> tuple[Facts, bool]:
        """Facts now; if they advise a re-read, step a frame and read again (bounded).
        Returns (facts, cleared). The frames stepped here have no keys held; a settled game
        stays settled (they are lag frames or a torn party slot being rewritten)."""
        f = read_facts(self.bridge, self.profile)
        tries = 0
        while f.retry_advised and tries < FACTS_RETRIES:
            self.bridge.set_keys([])
            self.bridge.step(1)
            tries += 1
            f = read_facts(self.bridge, self.profile)
        if f.mode_state.mode == OVERWORLD:
            self._talk_mode = None      # the player is free: the next box starts a new conversation
        if not f.retry_advised:
            self.ground.note(f.mode_state)      # the map's blocks as last seen (WP7.65)
        return f, not f.retry_advised

    def picture(self) -> bytes:
        return self.bridge.frame().tobytes()

    # -- time ----------------------------------------------------------------------

    def _step(self, keys, log: TextLog | None) -> ModeState:
        self.bridge.set_keys(keys)
        self.bridge.step(1)
        ms = self.mode()
        if log is not None:
            log.frame = self.bridge.frame_count()
            log.see(ms)
        if ms.mode == BATTLE and gmode.is_demonstration(ms):
            self._passed.add(PASSED_OLD_MAN if gmode.is_old_man_battle(ms) else PASSED_DEMO)
        elif ms.detail == "trainer_approach":
            self._passed.add(PASSED_TRAINER)
        if ms.mode == BATTLE and self._turn_at_press is not None:
            self._probe_not_used()
            self._probe_foe_turn()
        if ms.mode == BATTLE and self._run_tries_at_press is not None:
            self._probe_run()
            self._probe_last_out()
        if self._trail is not None:
            self._probe_trail()
        if self._spoke is not None:
            if self._spoke[0] < 0 and ms.mode != BATTLE:
                self._probe_spoke()
            text = box_text(ms)
            if text and (not self._spoke_texts or text != self._spoke_texts[-1]):
                # a box still printing is the same box: only its latest text is kept
                if self._spoke_texts and text.startswith(self._spoke_texts[-1]):
                    self._spoke_texts.pop()
                self._spoke_texts.append(text)
        if ms.mode == "other":
            self._probe_itemfinder()
        return ms

    def _probe_spoke(self) -> None:
        """The object a script runs for now (``explore.read_people``'s signal), on a frame of an A pressed free in the
        field. A script that shows its message and goes on by itself (``message``, ``waitmessage``, ``delay``,
        ``release``: the Jigglypuff of Pewter City's Pokémon Center) is over before the press has settled (item 123)."""
        p, br = self.profile, self.bridge
        selected = br.read8(p.symbol("gSelectedObjectEvent"))
        if not 0 < selected < OBJECT_EVENTS_COUNT:
            return
        base = p.symbol("gObjectEvents") + selected * OBJECT_EVENT_SIZE
        obj = br.read_range(base, OBJECT_EVENT_SIZE)
        if obj[0] & 1 and obj[OBJ_LOCAL_ID] == br.read16(p.symbol("gSpecialVar_LastTalked")):
            x, y = struct.unpack_from("<hh", obj, OBJ_CURRENT)
            self._spoke = (obj[OBJ_LOCAL_ID], (x - MAP_OFFSET, y - MAP_OFFSET))

    def _take_spoke(self, r: PressRecord) -> None:
        """Set ``r.spoke`` when the last press, an A that left the player as before, had an object's message go by."""
        spoke, texts, self._spoke = self._spoke, self._spoke_texts, None
        if spoke is None or spoke[0] < 0 or not texts or not _did_nothing_in_field(r):
            return
        who = self.on_spoke(spoke[0], spoke[1], "\n".join(texts)) if self.on_spoke is not None else None
        r.spoke = who or f"({spoke[1][0]},{spoke[1][1]})"

    def _probe_itemfinder(self) -> None:
        """The Itemfinder's dings and arrow (WP7.82): while its task runs, the dings played so far (``tDingNum``) and
        the way the arrow drawn with the newest one moves over the screen (its sprite), or the star drawn when the item
        is underfoot. One read of the task table on a frame that is neither battle nor free."""
        p, br = self.profile, self.bridge
        tasks = br.read_range(p.symbol("gTasks"), gmode.NUM_TASKS * gmode.TASK_SIZE)
        arrow, star = (p.symbol(f"Task_Itemfinder{w}SoundsAndAnims") | 1 for w in ("Response", "Underfoot"))
        for k in range(0, len(tasks), gmode.TASK_SIZE):
            func = int.from_bytes(tasks[k:k + 4], "little")
            if not tasks[k + 4] or func not in (arrow, star):
                continue
            dings = struct.unpack_from("<h", tasks, k + 8 + 2 * 5)[0]
            way = "star" if func == star else self._itemfinder_arrow()
            if dings > 0 and way is not None:
                self._passed = {w for w in self._passed if not w.startswith(PASSED_ITEMFINDER)}
                self._passed.add(f"{PASSED_ITEMFINDER}{dings}:{way}")
            return

    def _itemfinder_arrow(self) -> str | None:
        """The way the Itemfinder's arrow on the screen moves (``CreateArrowSprite``: ``spDeltaX``, ``spDeltaY``)."""
        p = self.profile
        sprites = self.bridge.read_range(p.symbol("gSprites"), 64 * gmode.SPRITE_SIZE)
        callback = (p.symbol("SpriteCallback_Arrow") | 1).to_bytes(4, "little")
        for k in range(0, len(sprites), gmode.SPRITE_SIZE):
            if sprites[k + SPRITE_CALLBACK:k + SPRITE_CALLBACK + 4] == callback:
                dx, dy = struct.unpack_from("<hh", sprites, k + gmode.SPRITE_DATA + 2)
                return ("left" if dx < 0 else "right") if dx else ("up" if dy < 0 else "down") if dy else None
        return None

    def _probe_trail(self) -> None:
        """The player object's tile and its behaviour now (``currentCoords``, ``currentMetatileBehavior``, set
        when a step begins), kept when the tile changes: the tiles a field direction press went over, for a slide
        on a spinning floor (WP7.60). Two small reads a frame, only during such a press and its settle."""
        raw = self.bridge.read_range(self._trail_at + OBJ_CURRENT, OBJ_CURRENT_BEHAVIOR - OBJ_CURRENT + 1)
        x, y = struct.unpack_from("<hh", raw, 0)
        tile, behavior = (x - MAP_OFFSET, y - MAP_OFFSET), raw[OBJ_CURRENT_BEHAVIOR - OBJ_CURRENT]
        if not self._trail or self._trail[-1][0] != tile:
            self._trail.append((tile, behavior))

    def _climbed(self, start: tuple[int, int, int, int], end: tuple[int, int, int, int]) -> bool:
        """From ``start`` to ``end`` (map group, number, x, y; the current map) is the way up a waterfall, each tile
        between them one (``FLDEFF_USE_WATERFALL``; WP7.78)."""
        (_, _, x, y), (_, _, x2, y2) = start, end
        if x != x2 or y2 >= y - 1:
            return False
        grid = pathfind.read_terrain(self.bridge, self.profile)
        return all(grid.falls(x, t) for t in range(y2 + 1, y))

    def _take_slide(self) -> "SlideSeen | None":
        """The slide the last press made, from its trail (``slide_seen``), and the trail forgotten (its tiles
        kept in ``_last_trail`` for ``_over_ledge``, WP7.61)."""
        trail, self._trail = self._trail, None
        self._last_trail = tuple(t for t, _ in trail) if trail else None
        self._fell = None
        if not trail:
            return None
        mb = _behaviors(_field_tables(self.profile))
        self._fell = next((("ice" if mb.ice.get(b) in (THIN_ICE, CRACKED_ICE) else "hole", t) for t, b in trail[1:]
                           if mb.ice.get(b) in (THIN_ICE, CRACKED_ICE) or b == mb.fall_warp), None)
        return slide_seen(trail, mb.spins, mb.ice, mb.waterfall)

    def _random_encounter(self) -> bool:
        """The last battle started is a random wild encounter (WP7.75): ``gMain.savedCallback`` is
        ``CB2_EndWildBattle`` (``DoStandardWildBattle``, a roamer, a Pokémon Tower ghost met in the grass of the
        floor) or the battle is a Safari Zone one, and it is no trainer battle. Scripted battles return elsewhere
        (``CB2_EndScriptedWildBattle``, ``CB2_EndMarowakBattle``, ``CB2_EndTrainerBattle``; pret battle_setup.c)."""
        from harness.gen3.party import BATTLE_TYPE_SAFARI, BATTLE_TYPE_TRAINER
        p, br = self.profile, self.bridge
        flags = br.read32(p.symbol("gBattleTypeFlags"))
        if flags & BATTLE_TYPE_TRAINER:
            return False
        saved = br.read32(p.symbol("gMain") + 8) & ~1         # struct Main: MainCallback savedCallback at 0x008
        if saved in {p.symbol(n) & ~1 for n in ("CB2_EndScriptedWildBattle", "CB2_EndMarowakBattle",
                                                 "CB2_EndTrainerBattle")}:
            return False
        return saved == p.symbol("CB2_EndWildBattle") & ~1 or bool(flags & BATTLE_TYPE_SAFARI)

    def _probe_run(self) -> None:
        """Whether the press tried to run from the battle and failed, or got away (WP2.22): two bytes
        and a pointer, read on battle frames of a press that began in a battle."""
        if self.bridge.read_range(self.profile.symbol("gBattleOutcome"), 1)[0] == B_OUTCOME_RAN:
            self._passed.add(PASSED_RAN_AWAY)
            self._passed.discard(PASSED_RUN_FAILED)
            return
        tries = self._run_tries()
        if tries is not None and tries > self._run_tries_at_press and PASSED_RAN_AWAY not in self._passed:
            self._passed.add(PASSED_RUN_FAILED)

    def _probe_last_out(self) -> None:
        """The player's Pokémon on the field once the battle has an outcome (WP2.30), for "blew your X out of the
        battle": X had been taken from the reading before the press, which the press's own switch makes wrong
        (Terra T18257). Single battles only, read on the first frame with an outcome."""
        br, p = self.bridge, self.profile
        if br.read_range(p.symbol("gBattleOutcome"), 1)[0] == 0:
            return
        if any(w.startswith(PASSED_LAST_OUT) for w in self._passed) or br.read8(p.symbol("gBattlersCount")) != 2:
            return
        species = br.read16(p.symbol("gBattleMons"))          # battler 0: the player's, species first
        if species:
            self._passed.add(PASSED_LAST_OUT + p.species_name(species))

    def _run_tries(self) -> int | None:
        """``gBattleStruct->runTries`` now, or None when no battle structure is allocated (WP2.22)."""
        ptr = self.bridge.read32(self.profile.symbol("gBattleStruct"))
        if not EWRAM_RANGE[0] <= ptr < EWRAM_RANGE[1] - BATTLE_STRUCT_RUN_TRIES:
            return None
        return self.bridge.read_range(ptr + BATTLE_STRUCT_RUN_TRIES, 1)[0]

    def _probe_not_used(self) -> None:
        """Whether the player's battler 0 is being kept from using its move in the turn the press began
        (see "a move not used" in the module docstring): a few bytes, read on battle frames only."""
        p, br = self.profile, self.bridge
        if br.read_range(p.symbol("gBattleResults") + BATTLE_RESULTS_TURN_COUNTER, 1)[0] != self._turn_at_press:
            return              # a later turn (a locked move goes on without a menu): not this press's choice
        if PASSED_FLED_FIRST not in self._passed \
                and br.read_range(p.symbol("gBattleOutcome"), 1)[0] == B_OUTCOME_MON_FLED:
            # WP7.93: HandleAction_Run (battle_main.c) of a wild foe sets the outcome with gBattlerAttacker the foe that
            # fled; battler 0's move came after it in the turn's order when its place is later (Terra T35050: "Chose
            # SLEEP POWDER: the battle ended: the wild Pokémon fled", the game's only text "Wild ENTEI fled!").
            count = min(br.read_range(p.symbol("gBattlersCount"), 1)[0], 4)
            order = list(br.read_range(p.symbol("gBattlerByTurnOrder"), 4)[:count])
            actions = br.read_range(p.symbol("gActionsByTurnOrder"), 4)
            foe = br.read_range(p.symbol("gBattlerAttacker"), 1)[0]
            if 0 in order and foe in order and foe != 0 and actions[order.index(0)] == B_ACTION_USE_MOVE \
                    and order.index(0) > order.index(foe):
                self._passed.add(PASSED_FLED_FIRST)
        flags = br.read_range(p.symbol("gProtectStructs"), 17)
        if flags[16] & 1 and br.read_range(p.symbol("gBattlerAttacker"), 1)[0] == 0 \
                and br.read_range(p.symbol("gBattleCommunication") + MISS_TYPE, 1)[0] == B_MSG_PROTECTED \
                and br.read_range(p.symbol("gMoveResultFlags"), 1)[0] & MOVE_RESULT_MISSED:
            # battler 1 (the foe in a single battle) is under Protect and cancelled the player's move: the review of
            # Dec 12, 2026 (Recover goes through a Protect and was told as blocked)
            self._passed.add(PASSED_FOE_PROTECT)
        for byte, bit, cause in PROTECT_STRUCT_FLAGS:
            if flags[byte] >> bit & 1:
                self._passed.add(PASSED_NOT_USED + cause)
        if br.read_range(p.symbol("gBattlerAttacker"), 1)[0] == 0:
            at = br.read32(p.symbol("gBattlescriptCurrInstr"))
            for first, after, cause in NOT_USED_SCRIPTS:
                if p.symbol(first) <= at < p.symbol(after):
                    self._passed.add(PASSED_NOT_USED + cause)
        if br.read16(p.symbol("gBattleMons") + BM_HP) == 0:
            # WP7.88: battler 0 fainted while the turn's actions had not reached its move (Terra T31962: "chose SLEEP
            # POWDER and battle text appeared", the foe's ANCIENTPOWER first). gCurrentTurnActionNumber indexes the
            # action running now (battle_main.c RunTurnActionsFunctions); a move used, or a faint from its own move
            # (recoil, Explosion), has the number at or past battler 0's place.
            count = min(br.read_range(p.symbol("gBattlersCount"), 1)[0], 4)
            order = br.read_range(p.symbol("gBattlerByTurnOrder"), 4)[:count]
            actions = br.read_range(p.symbol("gActionsByTurnOrder"), 4)
            now = br.read_range(p.symbol("gCurrentTurnActionNumber"), 1)[0]
            if 0 in order and actions[order.index(0)] == B_ACTION_USE_MOVE and now < order.index(0):
                self._passed.add(PASSED_NOT_USED + "fainted")

    def _probe_foe_turn(self) -> None:
        """What the foe did on this battle frame that the settled readings may not show (WP7.68; see
        ``PASSED_FOE_ITEM``): a foe trainer's item, and a player's Pokémon dragged out by Roar or Whirlwind.
        A few bytes a battle frame. Each is kept on the frame it begins, compared with the frame before (a frame
        that does not follow the last one read, after a state was loaded, has nothing before it)."""
        p, br = self.profile, self.bridge
        frame = br.frame_count()
        slots = br.read_range(p.symbol("gBattlerPartyIndexes"), 8)
        attacker = br.read_range(p.symbol("gBattlerAttacker"), 1)[0]
        positions = br.read_range(p.symbol("gBattlerPositions"), 4)
        foe = attacker < 4 and bool(positions[attacker] & 1)      # only the foe's actions count
        at = br.read32(p.symbol("gBattlescriptCurrInstr"))
        item_script = foe and p.symbol(FOE_ITEM_SCRIPTS[0]) <= at < p.symbol(FOE_ITEM_SCRIPTS[1])
        last, self._foe_frame = self._foe_frame, (frame, slots, item_script)
        if last is None or last[0] != frame - 1:
            last = None
        if item_script and not (last is not None and last[2]):
            item = br.read16(p.symbol("gLastUsedItem"))
            if item:
                self._passed.add(PASSED_FOE_ITEM + json.dumps(
                    {"frame": frame, "item": p.item_name(item), "foe": self._battler_name(attacker),
                     "trainer": self._trainer_now()}, sort_keys=True))
        if not foe or last is None or last[1] == slots:
            return
        move = br.read16(p.symbol("gCurrentMove"))
        if move not in DRAG_MOVES:
            return
        for battler in range(4):
            if positions[battler] & 1:
                continue
            old, new = last[1][2 * battler], slots[2 * battler]
            if old != new:
                self._passed.add(PASSED_DRAGGED + json.dumps(
                    {"frame": frame, "battler": battler, "from": old, "to": new,
                     "move": p.move_rom_names.get(move) or p.move_name(move).upper(),
                     "foe": self._battler_name(attacker)}, sort_keys=True))

    def _battler_name(self, battler: int) -> str:
        """The species of ``gBattleMons[battler]`` as the facts name it (WP7.68); "GHOST" in a GHOST battle without
        the Silph Scope, as ``party.mask_ghost`` reads the foe there."""
        from harness.gen3.party import BATTLE_MON_SIZE, BATTLE_TYPE_GHOST, BATTLE_TYPE_GHOST_UNVEILED, GHOST_NAME
        if self.bridge.read32(self.profile.symbol("gBattleTypeFlags")) & (BATTLE_TYPE_GHOST | BATTLE_TYPE_GHOST_UNVEILED) \
                == BATTLE_TYPE_GHOST:
            return GHOST_NAME
        species = self.bridge.read16(self.profile.symbol("gBattleMons") + battler * BATTLE_MON_SIZE)
        return self.profile.species_name(species)

    def _trainer_now(self) -> str | None:
        """The trainer of the battle running now as the battle text names them ("COOLTRAINER COLBY"), or None
        (WP7.68)."""
        from harness.gen3.party import BATTLE_TYPE_TRAINER
        from harness.gen3.trainers import trainer_name
        p, br = self.profile, self.bridge
        if not br.read32(p.symbol("gBattleTypeFlags")) & BATTLE_TYPE_TRAINER:
            return None
        try:
            from harness.gen3.reader import Reader
            rival = Reader(br, p).rival_name()
        except Exception:  # noqa: BLE001 - a name is a nicety
            rival = None
        return trainer_name(br, p, br.read16(p.symbol("gTrainerBattleOpponent_A")), rival)

    def _take_passed(self) -> frozenset[str]:
        passed, self._passed = frozenset(self._passed), set()
        return passed

    def settle(self, log: TextLog | None = None) -> Settle:
        """Step until settled (see the module docstring). Free if already settled."""
        if self.settled and self.last_settle is not None:
            return Settle("already", 0, self.last_settle.mode)
        self.bridge.set_keys([])
        ms = self.mode()
        if log is not None:
            log.frame = self.bridge.frame_count()
            log.see(ms)
        frames = 0
        watched = 0     # frames of a demonstration battle: not counted toward the cap
        ending = 0      # frames of the Hall of Fame and the end credits: not counted either (WP7.88)
        idle_run = 1 if ms.idle else 0
        quiet_run, last_sig = 0, None
        how = "cap"
        while True:
            if idle_run >= IDLE_FRAMES:
                how = "idle"
                break
            if quiet_eligible(ms):
                sig = self._sig.read(ms)
                quiet_run = quiet_run + 1 if sig == last_sig else 0
                last_sig = sig
                if quiet_run >= QUIET_FRAMES:
                    how = "quiet"
                    break
            else:
                quiet_run, last_sig = 0, None
            if frames - watched - ending >= self.cap or watched >= DEMO_CAP or ending >= ENDING_CAP:
                break
            ms = self._step([], log)
            frames += 1
            if gmode.is_demonstration(ms) or ms.detail == "trade":   # WP2.29: a trade's scene runs ~1,700 frames
                watched += 1
            elif ms.detail in ENDING_DETAILS:
                ending += 1
            idle_run = idle_run + 1 if ms.idle else 0
        result = Settle(how, frames, ms)
        self.settled = True
        self.last_settle = result
        item = self.bridge.read16(self.profile.symbol("gSpecialVar_ItemId"))
        if item:
            self._item_in_use = item     # the bag clears it on its return, before the act ends (WP7.39)
        return result

    def press(self, button: Button, log: TextLog | None) -> None:
        """One press of ``button``: held, then let go. With ``_keep_next`` set (by the caller, for this press only) a
        press of the bicycle on a Cycling Road slope may leave the button held for the next press of the run (see
        "Riding the slope")."""
        keep, self._keep_next = self._keep_next, False
        try:
            self._press(button, log, keep)
        finally:
            self._hold_for = None

    def _press(self, button: Button, log: TextLog | None, keep: bool) -> None:
        self.settled = False
        self._box_on_screen = None
        self._passed = set()
        self._turn_at_press = self.bridge.read_range(
            self.profile.symbol("gBattleResults") + BATTLE_RESULTS_TURN_COUNTER, 1)[0]
        ms = self.mode()
        self._run_tries_at_press = self._run_tries() if ms.mode == BATTLE else None
        self._trail = None
        self._push = None
        self._biking = False
        self._ride = None
        kept, self._kept = self._kept, None
        hold = self.profile.press_hold_frames
        if button in DIRECTIONS and ms.mode == OVERWORLD:
            avatar = self.bridge.read_range(self.profile.symbol("gPlayerAvatar"), AVATAR_OBJECT_ID + 1)
            self._trail_at = self.profile.symbol("gObjectEvents") + avatar[AVATAR_OBJECT_ID] * OBJECT_EVENT_SIZE
            self._trail = []
            self._probe_trail()
            hold = self._hold_for or self._direction_hold(button, avatar[AVATAR_FLAGS])
            self._biking = bool(avatar[AVATAR_FLAGS] & AVATAR_FLAG_BIKE)
            self._push = self._boulder_ahead(button, avatar[AVATAR_OBJECT_ID])
            if self._biking and (kept is not None or self._on_slope(button)):
                self._ride_slope(button, log, keep)
                return
        elif kept is not None:
            self.bridge.set_keys([])
        elif button in DIRECTIONS and ms.detail in ("town_map", "fly_map"):
            hold = REGION_MAP_HOLD_FRAMES      # one square per press (WP2.28)
        for _ in range(hold):
            self._step([button], log)
        for _ in range(self.profile.press_release_frames):
            self._step([], log)
        self.bridge.set_keys([])

    def _turn(self, t: TurnRun, index: int, before: Facts, cleared: bool, log: TextLog, settles: list[Settle],
              records: list[PressRecord]) -> tuple[Facts, bool, str | None]:
        """Run one ``Turn`` (see "Turning in place"): the facts after it, whether they were readable, its stop event."""
        button = t.direction
        ms = before.mode_state
        if kind(ms) != FIELD or not ms.idle:
            t.ended = "not_free"
            return before, cleared, TURN_FAILED
        flags = self.bridge.read8(self.profile.symbol("gPlayerAvatar") + AVATAR_FLAGS)
        way = "bicycle" if flags & AVATAR_FLAG_BIKE else "surfing" if flags & AVATAR_FLAG_SURFING else "foot"
        if not TURN_HOLD_FRAMES[way]:
            from harness.gen3.reader import Reader
            held = way == "bicycle" and Reader(self.bridge, self.profile).flag("FLAG_SYS_ON_CYCLING_ROAD")
            t.ended = "cycling_road" if held else way        # nobody gets off it there (FieldUseFunc_Bike)
            return before, cleared, TURN_FAILED
        if before.snapshot.facing == _DIR_WORD[button]:
            t.ended = "already"          # a tap the way the player faces takes a step
            return before, cleared, None
        tm = read_tilemap(self.bridge, self.profile, ms)
        if tm is not None and predict_step(tm, _DIR_WORD[button]) == "warp" and (
                tm.under == PRESS_WARP or tm.at(tm.player[0], tm.player[1] - 1) == DOOR):
            t.ended = "mat" if tm.under == PRESS_WARP else "door"       # the game takes even a tap that way through
            return before, cleared, TURN_FAILED
        boxes, structure = log.boxes, self._sig.structure()
        self._before_press(ms, button, auto=False)
        self._hold_for = TURN_HOLD_FRAMES[way]
        Executor.press(self, button, log)     # not the adapter's listening press: a turn tries no door or exit
        st = self.settle(log)
        settles.append(st)
        after, cleared = self.facts()
        event, row = decide(View.of(before), View.of(after), button, printed=log.boxes > boxes,
                            changed=self._sig.structure() != structure)
        turned = kind(after.mode_state) == FIELD and after.snapshot.facing == _DIR_WORD[button] \
            and View.of(after).pos == View.of(before).pos and View.of(after).map == View.of(before).map
        if turned:
            event = None                 # ``decide`` reads a direction press that did not move as blocked
        t.ended = "turned" if turned else "moved" if event is None else "stopped"
        t.record = PressRecord(index, button, t.run, before, after, st, log.boxes > boxes, False, "changed", event, row,
                               passed=self._take_passed())
        self._mark(t.record)
        records.append(t.record)
        return after, cleared, event

    def _on_slope(self, button: Button) -> bool:
        """The player's tile, or the tile ``button`` leads to, is a Cycling Road slope (WP7.63): read from the
        player object's behaviour and one cell of the grid."""
        from harness.gen3.tilemap import FieldGrid
        tile, behavior = self._trail[-1]
        mb = _behaviors(_field_tables(self.profile))
        if behavior in mb.pull_down:
            return True
        dx, dy = DIRECTIONS[button]
        n = (tile[0] + dx, tile[1] + dy)
        return FieldGrid(self.bridge, self.profile, n[0], n[1], 1, 1).behavior(*n) in mb.pull_down

    def _ride_slope(self, button: Button, log: TextLog | None, keep: bool) -> None:
        """A press of the bicycle on or onto a Cycling Road slope (see "Riding the slope"): UP held until the bike
        enters ground that is not a slope (let go as that step begins, so it stops there) or has gone no further
        for ``slope_tile_frames`` and 2 frames; LEFT or RIGHT held until the bike begins its step to the next
        tile; DOWN held ``fast_hold_frames``. Each also ends when the field is no longer free (a battle, a trainer
        who saw the player, a message) or at ``SLOPE_CAP`` frames. With ``keep``, a press that moved the bike and
        left it on a slope tile keeps its button held (``_kept``) and the bike does not roll; otherwise the button is
        let go and the settle sees the roll."""
        mb = _behaviors(_field_tables(self.profile))
        start = reached = self._trail[-1][0]
        on_slope = self._trail[-1][1] in mb.pull_down
        if button == Button.DOWN:
            for _ in range(self.profile.fast_hold_frames):
                self._step([button], log)
            self.bridge.set_keys([])
            self._ride = (button, start, self._trail[-1][0], "down")
            return
        wait = self.profile.slope_tile_frames + 2
        since, frames, stop = 0, 0, "cap"
        while frames < SLOPE_CAP:
            ms = self._step([button], log)
            frames += 1
            tile, behavior = self._trail[-1]
            if ms.mode != OVERWORLD or ms.detail not in ("walking", "free"):
                stop = "interrupted"
                break
            if tile != reached:
                reached, since = tile, 0
                on_slope = behavior in mb.pull_down
                if button != Button.UP:
                    stop = "moved"
                    break
                if not on_slope:
                    stop = "level"
                    break
                continue
            since += 1
            if since > wait:
                stop = "blocked"
                break
        self._ride = (button, start, reached, stop)
        if keep and reached != start and on_slope and stop in ("moved", "blocked"):
            self._kept = button
            return
        self.bridge.set_keys([])

    def _take_ride(self, after: Facts) -> "SlopeRide | None":
        """The last press's ride on a slope (``_ride``), ending where ``after`` stands, and forgotten."""
        ride, self._ride = self._ride, None
        if ride is None:
            return None
        button, start, reached, stop = ride
        s = after.snapshot
        trail = self._last_trail or ()
        cut = [i for i in range(1, len(trail))
               if abs(trail[i][0] - trail[i - 1][0]) + abs(trail[i][1] - trail[i - 1][1]) > 2]
        entered = trail[cut[-1]] if cut else None       # coordinates jump where the bike crossed into a map
        return SlopeRide(button, start, reached, (s.x, s.y), stop, kept=self._kept is not None, entered=entered)

    def _let_go(self, log: TextLog | None, settles: list[Settle]) -> bool:
        """Let go of a button a slope press left held (``_kept``) and settle: the bike rolls to where it stops. True
        when there was one."""
        if self._kept is None:
            return False
        self._kept = None
        self.bridge.set_keys([])
        self.settled = False
        settles.append(self.settle(log))
        return True

    def _slope_roll(self) -> tuple[tuple[int, int], tuple[int, int]] | None:
        """(the tile the last field direction press reached, where the player came to rest) when it was made on
        the bicycle and the player went on over a Cycling Road slope after it (``MB_CYCLING_ROAD_PULL_DOWN``:
        with no key held the bicycle rolls south, ``BikeInputHandler_Normal`` / ``BikeTransition_Downhill``);
        None otherwise (WP7.61: UP on Route 17's slope went a tile up and rolled back, and was told "could not
        move")."""
        trail = self._last_trail
        if not self._biking or not trail or len(trail) < 3:
            return None
        from harness.gen3.tilemap import FieldGrid
        xs = [t[0] for t in trail]
        ys = [t[1] for t in trail]
        grid = FieldGrid(self.bridge, self.profile, min(xs), min(ys), max(xs) - min(xs) + 1, max(ys) - min(ys) + 1)
        if not any(grid.behavior(*t) in grid.mb.pull_down for t in trail[1:]):
            return None
        if any(grid.behavior(*t) in grid.mb.ledges for t in trail[1:-1]) and len(trail) == 3:
            return None                     # a ledge jump that ended on the slope's foot
        return trail[1], trail[-1]

    def _over_ledge(self) -> bool | None:
        """Whether the last field direction press went over a ledge tile (WP7.61): a ledge jump passes the
        player object over the ledge (``currentCoords`` is on it for part of the jump) and lands past it. Two
        tiles on a bicycle or in the water at the old 12-frame hold went over no ledge and were told as
        jumps (44 times in three games of Dec 8, 2026). None when the press's tiles were not read."""
        trail = self._last_trail
        if not trail:
            return None
        if len(trail) < 3:
            return False
        from harness.gen3.tilemap import FieldGrid
        xs = [t[0] for t in trail]
        ys = [t[1] for t in trail]
        grid = FieldGrid(self.bridge, self.profile, min(xs), min(ys), max(xs) - min(xs) + 1, max(ys) - min(ys) + 1)
        return any(grid.behavior(*t) in grid.mb.ledges for t in trail[1:-1])

    def _boulder_ahead(self, button: Button, me: int) -> tuple[int, int, tuple[int, int], Button] | None:
        """The boulder (``OBJ_EVENT_GFX_PUSHABLE_BOULDER``) on the tile a field direction press faces, as
        (object index, localId, map tile, button), or None (WP7.61: ``TryPushBoulder``)."""
        objects = self.bridge.read_range(self.profile.symbol("gObjectEvents"), OBJECT_EVENT_SIZE * OBJECT_EVENTS_COUNT)
        px, py = struct.unpack_from("<hh", objects, me * OBJECT_EVENT_SIZE + OBJ_CURRENT)
        dx, dy = DIRECTIONS[button]
        front = (px + dx, py + dy)
        for k in range(OBJECT_EVENTS_COUNT):
            base = k * OBJECT_EVENT_SIZE
            if k == me or not objects[base + OBJ_FLAGS0] & 1 or objects[base + OBJ_GRAPHICS_ID] != GFX_BOULDER:
                continue
            if struct.unpack_from("<hh", objects, base + OBJ_CURRENT) == front:
                return k, objects[base + OBJ_LOCAL_ID], (front[0] - MAP_OFFSET, front[1] - MAP_OFFSET), button
        return None

    def _boulder_at(self, tile: tuple[int, int]) -> bool:
        """An active boulder object (``OBJ_EVENT_GFX_PUSHABLE_BOULDER``) stands on map tile ``tile`` now (WP7.69)."""
        objects = self.bridge.read_range(self.profile.symbol("gObjectEvents"), OBJECT_EVENT_SIZE * OBJECT_EVENTS_COUNT)
        for k in range(OBJECT_EVENTS_COUNT):
            base = k * OBJECT_EVENT_SIZE
            if objects[base + OBJ_FLAGS0] & 1 and objects[base + OBJ_GRAPHICS_ID] == GFX_BOULDER:
                x, y = struct.unpack_from("<hh", objects, base + OBJ_CURRENT)
                if (x - MAP_OFFSET, y - MAP_OFFSET) == tile:
                    return True
        return False

    def _take_push(self) -> "BoulderPush | None":
        """What the last press did to the boulder in front of it (``_boulder_ahead``): moved a tile the way of
        the press, or removed after landing on a hole (``HandleBoulderFallThroughHole``); None when it stayed
        (no Strength, or something behind it) or there was none. The record forgotten."""
        seen, self._push = self._push, None
        if seen is None:
            return None
        k, local, at, button = seen
        dx, dy = DIRECTIONS[button]
        to = (at[0] + dx, at[1] + dy)
        raw = self.bridge.read_range(self.profile.symbol("gObjectEvents") + k * OBJECT_EVENT_SIZE, OBJECT_EVENT_SIZE)
        if raw[OBJ_FLAGS0] & 1 and raw[OBJ_LOCAL_ID] == local and raw[OBJ_GRAPHICS_ID] == GFX_BOULDER:
            x, y = struct.unpack_from("<hh", raw, OBJ_CURRENT)
            if (x - MAP_OFFSET, y - MAP_OFFSET) == to:
                return self._told_push(BoulderPush(at, to, fell=False), local)
            return None
        from harness.gen3.tilemap import FieldGrid
        grid = FieldGrid(self.bridge, self.profile, to[0], to[1], 1, 1)
        if grid.behavior(*to) == grid.mb.fall_warp:
            return self._told_push(BoulderPush(at, to, fell=True), local)
        return None

    def _told_push(self, push: "BoulderPush", local: int) -> "BoulderPush":
        if self.on_push is not None:
            self.on_push(push, local)
        return push

    def _direction_hold(self, button: Button, flags: int) -> int:
        """Frames to hold a direction in the field so that one press is one tile (WP7.61): the profile's
        hold on foot; ``fast_hold_frames`` on the bicycle, and surfing toward the way the player faces (a
        surfer's turn takes 8 frames before the tile, so a turning surfer keeps the normal hold)."""
        if flags & AVATAR_FLAG_BIKE:
            return self.profile.fast_hold_frames
        if flags & AVATAR_FLAG_SURFING:
            facing = self.bridge.read8(self._trail_at + OBJ_FACING) & 0x0F
            if FACING_DIRS.get(facing) == button:
                return self.profile.fast_hold_frames
        return self.profile.press_hold_frames

    # -- text boxes for a watcher (see "Text boxes as they go by") ------------------

    def _report_box(self, text: str, mode: str, *, advance: bool, auto: bool = False,
                    button: Button | None = None, gone: bool = False) -> None:
        if self.on_text_box is None or self._reported is None or text in self._reported:
            return
        if gone and set(text.split("\n")) <= {line for t in self._reported for line in t.split("\n")}:
            # A box the text log kept whole across a scroll, whose screens were each reported
            # already as A or B went out on them.
            self._reported.add(text)
            return
        self._reported.add(text)
        new = self._talk_mode != mode
        self._talk_mode = mode
        try:
            self.on_text_box({"text": text, "mode": mode, "new": new, "advance": advance, "auto": auto,
                              "button": button.value if button is not None else None})
        except Exception:
            pass

    def _box_gone(self, text: str, mode: str) -> None:
        """The text log kept a box (it ended): report it unless it was reported already, then forget every
        box reported before it, so that the same text after another box is reported again (WP7.59)."""
        self._report_box(text, mode, advance=False, gone=True)
        if self._reported is not None:
            self._reported = {text}

    def _before_press(self, ms: ModeState, button: Button, auto: bool) -> None:
        """A or B is about to be pressed on ``ms``: report a finished box waiting for it."""
        if self.on_text_box is None or button not in (Button.A, Button.B):
            return
        if not (ms.idle and ms.waiting_for == ADVANCE_TEXT and kind(ms) == TEXT and ms.detail != "unknown"):
            return
        text = waiting_message(ms)
        if text is not None:
            self._report_box(text, ms.mode, advance=True, auto=auto, button=button)

    def _report_end(self, ms: ModeState) -> None:
        """The act ends on ``ms``: report its message, if it is a box or a question."""
        if self.on_text_box is None or ms.text_printing or kind(ms) not in (TEXT, QUESTION):
            return
        text = box_text(ms) or waiting_message(ms)
        if text is not None:
            self._report_box(text, ms.mode, advance=False)
            self._box_on_screen = text

    # -- a whole act ---------------------------------------------------------------

    def run(self, presses: Sequence[Press | WalkTo | GoTo | Choose | Explore], *, auto_advance_text: bool = False,
            walk_around: WalkAround | None = None, explore: bool | None = None,
            claim_test: Any = None) -> tuple[ActResult, dict[str, Any], list[PressRecord]]:
        """Run the model's presses and walks, then (with ``auto_advance_text``) page through
        plain text. Returns the result, its details and every press record, auto presses
        last (marked ``auto``), so that the caller can see every settled reading. With
        ``walk_around`` a blocked leading run of direction presses may be walked around (see
        "Walking around"). ``explore`` True: an ``Explore`` may walk (once per act; see
        "Exploring"); anything else: it presses nothing. ``claim_test``: the open offer's target
        (a dict), which a ``ClaimTest`` walks toward once per act (see "Testing a claim"); anything
        false: it presses nothing."""
        self.repeat_note = None
        self.last_text_modes = {}
        self.last_final_box = None
        buttons: list[tuple[Button | WalkTo | GoTo | Choose, int]] = []
        for i, p in enumerate(presses):
            if isinstance(p, WALKS):
                buttons.append((p, i))      # one press toward the limit
                continue
            if p.count < 1:
                raise ValueError(f"press count must be at least 1, got {p.count}")
            buttons.extend((Button(p.button), i) for _ in range(p.count))
        if len(buttons) > MAX_PRESSES_PER_TURN:
            raise ValueError(f"{len(buttons)} presses requested; at most {MAX_PRESSES_PER_TURN} per turn")

        start_frame = self.bridge.frame_count()
        self._acts += 1
        self._item_in_use = self.bridge.read16(self.profile.symbol("gSpecialVar_ItemId"))
        first = self.settle()
        settles = [first]
        before, cleared = self.facts()
        s = before.snapshot
        if self._end is not None and self._end != (s.map_group, s.map_num, s.x, s.y):
            self._left = {}         # the game was moved under us (a state loaded without forget_text_boxes)
        # The map's size, to tell a step over its edge from a door or stairs (a map change ends the
        # sequence, so the map the act starts on is the map of every press that may change it).
        size = pathfind.map_dimensions(self.bridge, self.profile) if before.mode_state.mode == OVERWORLD else None
        unreadable = 0 if cleared else 1
        start_facts = before
        watch0 = read_watch(self.bridge, self.profile)        # WP2.28: elevator doors, a Pokémon sent to the PC
        self.ground.begin(before.mode_state)                  # WP7.65: the ground a script opens or closes
        clear0 = read_clearables(self.bridge, self.profile)   # WP7.66: a tree cut, a rock smashed
        dark0 = flash_level(self.bridge, self.profile) if before.mode_state.mode == OVERWORLD else 0     # WP7.92
        watching = self.on_text_box is not None
        self._reported = ({self._box_on_screen} if self._box_on_screen else set()) if watching else None
        log = TextLog(before.mode_state, limit=AUTO_MAX_SEEN_TEXTS if auto_advance_text else MAX_SEEN_TEXTS,
                      menu_messages=auto_advance_text,
                      on_commit=self._box_gone if watching else None,
                      chars=MAX_INTRO_SEEN_CHARS if before.data.get("intro") else MAX_SEEN_CHARS)
        records: list[PressRecord] = []
        timeline: list[PressRecord | WalkRun | ChooseRun] = []   # the model's presses, walks and choices
        ran: list[Button | WalkTo | GoTo | Choose] = []       # ActResult.executed
        walks: list[WalkRun] = []
        sent: list[tuple[WalkRun, WalkTo | GoTo, str]] = []   # each walk_to and go_to, as sent, and the map it was sent on
        chooses: list[ChooseRun] = []
        types: list[TypeRun] = []
        turns: list[TurnRun] = []
        explores: list[ExploreRun] = []
        explore_ok = explore is True     # one explore that walked uses the offer up
        tests: list[ClaimTestRun] = []
        test_spec = claim_test if isinstance(claim_test, dict) and claim_test else None   # once per act
        stop: str | None = None
        skipped: list[int] = []     # repeats of a blocked move that were dropped to reach an A, B, START or SELECT
        note: str | None = None     # ActResult.blocked_note: what stopped the last blocked move (see "Notes on the map")
        note_tile: tuple[int, int] | None = None   # the tile that note is about
        note_from_a = False         # ... and it is what an A that did nothing met (``facing_note``)
        block_note: tuple[str, tuple[int, int], tuple[int, int]] | None = None   # a block on someone (WP7.94)
        # The leading run of direction presses, where the act started, for walking around a block.
        lead = 0
        for b, _ in buttons:
            if isinstance(b, WALKS) or b not in DIRECTIONS:
                break
            lead += 1
        origin = (before.snapshot.x, before.snapshot.y)
        origin_map = (before.snapshot.map_group, before.snapshot.map_num)
        origin_free = cleared and before.mode_state.mode == OVERWORLD
        detours: list[DetourRun] = []
        # Signs of this map read before this act (WP7.22: a run cut short by one is walked around).
        reads0 = self._sign_reads(origin_map) if walk_around is not None and auto_advance_text else {}
        early: tuple[dict[str, Any], list[PressRecord], int] | None = None   # auto-advance before a detour
        went_on: list[int] = []     # START then a choose (WP7.48); B that left the player free (WP7.92)
        cut_from: int | None = None   # with ``stop``: the first entry of ``buttons`` past the item that ended the act
        item_start = before           # the facts before the item that ran last
        pagings: list[PagedRun] = []  # plain text paged before an item that cannot run while it is up (WP7.49)
        counted = 0                   # texts of the log a paging has counted
        stood = self._standing(before)   # who stands where as a press goes out, and as the one before it did (WP7.80)
        index = -1
        while index + 1 < len(buttons):
            index += 1
            button, run = buttons[index]
            # item 112: a direction after a choose ("YES", DOWN) can do nothing on plain text either
            steer = isinstance(button, Button) and button in DIRECTIONS \
                and any(isinstance(b, Choose) for b, _ in buttons[:index])
            if auto_advance_text and (isinstance(button, _PAGED_FOR) or steer) and self.last_settle is not None \
                    and auto_stop(before.mode_state, self.last_settle.how, cleared) is None:
                # The walk, go_to, explore, choose or type would fail only because plain text is up (a won
                # battle's messages after the move that won it, "Please come again!" after SEE YA!): page
                # it as auto-advance would at the end of the act, then run the item (see "Text paged
                # before an item").
                p = PagedRun(index, len(records))
                from_map = (before.snapshot.map_group, before.snapshot.map_num)
                before, auto_p, p.records, cleared = self._auto_advance(before, cleared, log, settles)
                unreadable += auto_p["unresolved"]
                p.ended, p.detail, p.ways = auto_p["ended"], auto_p["detail"], auto_p.get("ways")
                log.flush(before.mode_state)
                p.boxes, counted = len(log.done) - counted, len(log.done)
                pagings.append(p)
                timeline.append(p)
                if (before.snapshot.map_group, before.snapshot.map_num) != from_map:
                    # WP8.59: the text led to another place (YES to the Safari Zone's clerk, then a walk_to the
                    # tile (4,1) of the room just left: Terra T17563): as any map change, it ends the act
                    stop, cut_from = MAP_CHANGED, index
                    break
                if steer and p.ended != "free":     # it was meant for the field, not for this menu or question
                    stop, cut_from = MODE_CHANGED, index
                    break
            item_start = before
            if isinstance(button, Turn):
                turn = TurnRun(run, Button(button.direction))
                turns.append(turn)
                timeline.append(turn)
                ran.append(button)
                before, cleared, event = self._turn(turn, index, before, cleared, log, settles, records)
                unreadable += 0 if cleared else 1
                if event is not None and (index < len(buttons) - 1 or event == TURN_FAILED):
                    stop = event
                    break
                continue
            if isinstance(button, TypeName):
                t = TypeRun(len(types), run, button.text)
                types.append(t)
                timeline.append(t)
                ran.append(button)
                before, cleared, event = self._type(t, index, before, cleared, log, settles, records)
                unreadable += t.unreadable
                # As a choose: the OK's own stop event ends the act when items are left; a type that
                # confirmed nothing says so with its event even when it was the last item.
                if event is not None and (index < len(buttons) - 1 or event == NAME_FAILED):
                    stop = event
                    break
                continue
            if isinstance(button, Choose):
                c = ChooseRun(len(chooses), run, button.name)
                chooses.append(c)
                timeline.append(c)
                ran.append(button)
                before, cleared, event = self._choose(c, index, before, cleared, log, settles, records)
                unreadable += c.unreadable
                struggler = fight_struggles(c.records[-1]) if c.ended == "chosen" and c.records else None
                encored = fight_under_encore(c.records[-1]) if c.ended == "chosen" and c.records \
                    and struggler is None else None
                if struggler is not None:
                    # No PP left in any move: FIGHT used Struggle at once, and a move named next was that
                    # choice (WP7.66; Luna T5165 to T5871: 'could not choose "CUT" because no menu is open').
                    if index < len(buttons) - 1 and isinstance(buttons[index + 1][0], Choose) \
                            and (_move_named(struggler, buttons[index + 1][0].name) is not None
                                 or normal_name(buttons[index + 1][0].name) == "struggle"):
                        index += 1
                        m = ChooseRun(len(chooses), buttons[index][1], buttons[index][0].name, ended="struggle",
                                      detail=c.detail, label="STRUGGLE")
                        chooses.append(m)
                        ran.append(buttons[index][0])
                        if normal_name(m.name) != "struggle":
                            timeline.append(m)          # a move of its own: say it was not used
                if encored is not None:
                    # FIGHT under Encore used the move at once: a move named next was that choice (WP7.36).
                    c.encore = encored.encored_move
                    if index < len(buttons) - 1 and isinstance(buttons[index + 1][0], Choose) \
                            and _move_named(encored, buttons[index + 1][0].name) is not None:
                        index += 1
                        m = ChooseRun(len(chooses), buttons[index][1], buttons[index][0].name, ended="encore",
                                      detail=c.detail, label=c.encore, encore=c.encore)
                        chooses.append(m)
                        ran.append(buttons[index][0])
                        if _move_named(encored, m.name) != encored.encored_move_id:
                            timeline.append(m)          # another move: say it was not used
                if event is not None and event != CHOICE_FAILED and index < len(buttons) - 1 \
                        and isinstance(buttons[index + 1][0], Choose):
                    # A choose after a choose is matched against the menu the first one opened, when
                    # that is a menu the reader lists and not a yes/no question (see "A chain of chooses").
                    c.went_on, c.held = self._chain_goes_on(c, cleared)
                    if c.went_on:
                        continue
                if event is not None and event != CHOICE_FAILED and index < len(buttons) - 1 \
                        and buttons[index + 1][0] == Button.B and self._start_again_goes_on(c, cleared):
                    # WP7.92 (item 159): CLOSE POKéDEX (or the like) went back to the start menu it was opened from, and
                    # B comes next: B leaves the start menu, which the model had seen (Terra T33106, T33241, T33300)
                    c.went_on = "start_menu"
                    continue
                if event is not None and event != CHOICE_FAILED and index < len(buttons) - 1 \
                        and not isinstance(buttons[index + 1][0], Choose) \
                        and (self._free_goes_on(c, cleared)
                             or (isinstance(buttons[index + 1][0], Button) and self._reorder_goes_on(c, cleared))):
                    # WP7.74: a choose that closed the dialog and left the player free to move ("Chose NO: the
                    # dialog closed and you can move") goes on to a press or a walk sent after it (Terra T8098, T8203)
                    c.went_on = "free"
                    continue
                if event is not None and (index < len(buttons) - 1 or event == CHOICE_FAILED):
                    stop = event        # as for presses; a choose that pressed no A says so even when last
                    if event != CHOICE_FAILED:
                        c.cut = len({r for _, r in buttons[index + 1:]})
                        c.cut_first = next((b for b, r in buttons[index + 1:] if r != buttons[index][1]), None)
                        if c.held is None and _is_yes_no(self.menu_reading() if cleared else before.mode_state):
                            c.held = "yes_no"
                    break
                continue
            if isinstance(button, ClaimTest):
                ct = ClaimTestRun(run)
                tests.append(ct)
                timeline.append(ct)
                ran.append(button)
                again = len(tests) > 1 and any(t.used for t in tests[:-1])
                before, cleared, event = self._claim_test(ct, index, before, cleared, log, settles, records, walks,
                                                          None if again else test_spec)
                if again:
                    ct.ended = "again"
                for leg in ct.legs:
                    unreadable += leg.unreadable
                if ct.ended == "blocked" and ct.legs:
                    note = ct.legs[-1].blocked_note
                # As a go_to: a test that did not get there says so with its event even when it was last.
                if event is not None:
                    stop = event
                    break
                continue
            if isinstance(button, Explore):
                ex = ExploreRun(len(walks) + len(detours), run, None, again=explore is True and not explore_ok)
                walks.append(ex)
                explores.append(ex)
                timeline.append(ex)
                ran.append(button)
                before, cleared, event = self._explore(ex, index, before, cleared, log, settles, records, explore_ok)
                unreadable += ex.unreadable
                if ex.records:
                    explore_ok = False
                if ex.ended == "blocked":
                    note = ex.blocked_note
                # As a walk_to, except that an explore that pressed nothing says so with its event even
                # when nothing was left to run (see "Exploring").
                if event is not None and (index < len(buttons) - 1 or not ex.records):
                    stop = event
                    break
                continue
            if isinstance(button, GoTo):
                go = GoRun(len(walks) + len(detours), run, None, place=button.place, sent=button.place)
                walks.append(go)
                sent.append((go, button, f"{before.snapshot.map_group}.{before.snapshot.map_num}"))
                timeline.append(go)
                ran.append(button)
                before, cleared, event = self._go(go, index, before, cleared, log, settles, records)
                unreadable += go.unreadable
                if go.ended == "blocked":
                    note = go.blocked_note
                # Unlike a walk_to, a go_to that did not get to its place says so with its event
                # even when nothing was left to run (see "Going to a place").
                if event is not None and (index < len(buttons) - 1 or not go.reached):
                    stop = event
                    break
                continue
            if isinstance(button, WalkTo):
                walk = WalkRun(len(walks) + len(detours), run, (button.x, button.y))
                walks.append(walk)
                sent.append((walk, button, f"{before.snapshot.map_group}.{before.snapshot.map_num}"))
                timeline.append(walk)
                ran.append(button)
                before, cleared, event = self._walk(walk, index, before, cleared, log, settles, records)
                unreadable += walk.unreadable
                if walk.ended == "blocked":
                    note = walk.blocked_note
                if event is not None and index < len(buttons) - 1:
                    stop = event        # a walk that did not get there ends the sequence
                    break
                continue
            boxes = log.boxes
            structure_before = self._sig.structure()
            state_before = self._sig.read(before.mode_state)
            picture_before = self.bridge.frame()
            off_edge = False
            earlier, stood = stood, self._standing(before)
            if button in DIRECTIONS and size is not None:
                dx, dy = DIRECTIONS[button]
                tx, ty = before.snapshot.x + dx, before.snapshot.y + dy
                off_edge = not (0 <= tx < size[0] and 0 <= ty < size[1])
            self._before_press(before.mode_state, button, auto=False)
            self._spoke_texts = []
            self._spoke = (-1, (0, 0)) if button == Button.A and kind(before.mode_state) == FIELD else None
            # On a Cycling Road slope the pad stays held into the next UP, LEFT or RIGHT (see "Riding the slope")
            self._keep_next = index + 1 < len(buttons) and buttons[index + 1][0] in _HOLD_ON
            self.press(button, log)
            if self._kept is not None:
                st = Settle("held", 0, self.mode())
            else:
                st = self.settle(log)
            settles.append(st)
            after, cleared = self.facts()
            unreadable += 0 if cleared else 1
            printed = log.boxes > boxes
            changed = self._sig.structure() != structure_before
            look = _look(state_before, self._sig.read(after.mode_state), picture_before, self.bridge.frame())
            slid = self._take_slide()
            pushed = self._take_push()
            ride = self._take_ride(after)
            roll = _ride_roll(ride) if ride is not None else self._slope_roll()
            event, row = decide(View.of(before), View.of(after), button, printed=printed, changed=changed,
                                slid=slid is not None or roll is not None, pushed=pushed is not None)
            records.append(PressRecord(index, button, run, before, after, st, printed, changed, look, event, row,
                                       passed=self._take_passed(), off_edge=off_edge, slide=slid, push=pushed,
                                       ledge=self._over_ledge(), roll=roll, ride=ride))
            self._take_spoke(records[-1])
            self._mark(records[-1])
            timeline.append(records[-1])
            ran.append(button)
            if event == BLOCKED:
                note = self._blocked_note(button, after)
                note_tile = _facing_tile(after)
                note_from_a = False
                # WP7.94 (item 168): kept to see at the act's end whether the one it names is still there
                block_note = (note, (after.snapshot.map_group, after.snapshot.map_num), note_tile) \
                    if note is not None and note_tile is not None \
                    and object_at(self.bridge, self.profile, *note_tile) is not None else None
            elif button == Button.A and records[-1].spoke is None and _did_nothing_in_field(records[-1]) and \
                    (note is None or note_tile != _facing_tile(after)):
                # An A at the tile a block was just explained for keeps that explanation.
                note = self._stepped_note(facing_note(self.bridge, self.profile, after.mode_state, names=self._names()),
                                          after, earlier, stood) or note
                if note is not None and note.endswith(", is water.") and surf_usable(after) \
                        and no_surf_ahead(self.bridge, self.profile):
                    note += NO_SURF               # WP7.82: Cycling Road's water
                note_tile, note_from_a = _facing_tile(after), True
            elif button == Button.A and note is not None and (records[-1].spoke is not None
                                                             or not _did_nothing_in_field(records[-1])):
                # WP8.59: this A opened something, so what an earlier A met is no longer the end of it (Terra T16250
                # found an Ultra Ball with its fifth A and was told "Nothing to interact with: ... (17,21)", and then
                # stored the ball at (17,21)); nor is A still to be pressed to Surf (Luna T42516).
                if note_from_a:
                    note = None
                elif kind(records[-1].before.mode_state) == FIELD and note_tile == _facing_tile(after) \
                        and _advises_a(note):
                    # WP7.94 (item 168): the block's note said to press A there, and this A did (Qwen 4 T17252 checked
                    # the item ball at (5,7) and got the Secret Key, and was still told to face it and press A)
                    note = _advice_followed(note)
                else:
                    note = note.replace(SURF_PRESS, "")
            before = after
            if event is not None and event != BLOCKED and early is None and index < lead - 1 \
                    and _sign_read_before(records[-1], reads0):
                # A run cut short by a sign read before (WP7.22): close its text as auto-advance would
                # at the end of the act, then walk around it as around a block, when the player is free.
                done_before = len(log.done)
                before, auto0, auto0_records, cleared = self._auto_advance(before, cleared, log, settles)
                unreadable += auto0.pop("unresolved")
                early = (auto0, auto0_records, done_before)
                if auto0["ended"] == "free":
                    detour = DetourRun(len(walks) + len(detours), run, None, run_presses=lead, blocked_press=index,
                                       sign=records[-1].sign)
                    detours.append(detour)
                    directions = [_DIR_WORD[b] for b, _ in buttons[:lead]]
                    before, cleared, event2 = self._detour(detour, index, before, cleared, log, settles, records,
                                                           origin, origin_map, origin_free, directions, walk_around)
                    if detour.ended != "refused":
                        unreadable += detour.unreadable
                        timeline.append(detour)
                        ran.append(WalkTo(*detour.target))
                        if event2 is None:                   # around it: go on as if the run had completed
                            index = lead - 1
                            continue
                        if detour.ended == "blocked":
                            note = detour.blocked_note
                        stop, cut_from = event2, lead        # the detour stood for the whole leading run
                        break
            if event == BLOCKED and walk_around is not None and index < lead:
                detour = DetourRun(len(walks) + len(detours), run, None, run_presses=lead, blocked_press=index)
                detours.append(detour)
                directions = [_DIR_WORD[b] for b, _ in buttons[:lead]]
                before, cleared, event = self._detour(detour, index, before, cleared, log, settles, records,
                                                      origin, origin_map, origin_free, directions, walk_around)
                if detour.ended != "refused":
                    unreadable += detour.unreadable
                    timeline.append(detour)
                    ran.append(WalkTo(*detour.target))     # the truth: a walk the harness made
                    if event is None:                        # around it: go on as if the run had completed
                        index = lead - 1
                        continue
                    if detour.ended == "blocked":
                        note = detour.blocked_note
                    stop, cut_from = event, lead             # the run did not complete
                    break
                event = BLOCKED                              # refused: exactly as without the switch
            if event == MODE_CHANGED and button == Button.START and index < len(buttons) - 1 \
                    and isinstance(buttons[index + 1][0], Choose) and self._start_goes_on(records[-1], cleared):
                # START opened the start menu and a choose comes next: the choose reads the menu when it
                # runs and presses nothing on a name that is not there, so it is not blind (see "A chain
                # of chooses"; WP7.48: Qwen 4 35B sent START then a choose on 9 turns of the Dec 4 bench).
                went_on.append(index)
                continue
            if event is not None and event not in (MAP_CHANGED, BLOCKED) and button == Button.B \
                    and index < len(buttons) - 1 and isinstance(buttons[index + 1][0], (Button, WalkTo, GoTo)) \
                    and self._close_goes_on(records[-1], cleared):
                # WP7.92 (item 159): B closed the start menu (or a screen of it) and left the player free in the field,
                # idle, on the same map: a press or walk sent after it is not blind (Terra lost a turn after each of 8
                # Pokédex checks: "The menu closed after B, so the action you sent after it was not run")
                went_on.append(index)
                continue
            if event is not None and index < len(buttons) - 1:
                if event == BLOCKED:
                    # Walking into something and then pressing A is how a player talks to a person or
                    # checks a thing, so a block ends the walking, not a press that is not a move.
                    # A walk is a move: it does not go on after a block.
                    rest = next((j for j in range(index + 1, len(buttons)) if buttons[j][1] != run), None)
                    if rest is not None and not isinstance(buttons[rest][0], WALKS) \
                            and buttons[rest][0] not in DIRECTIONS:
                        skipped.extend(range(index + 1, rest))
                        index = rest - 1
                        continue
                stop = event
                break
        if self._let_go(log, settles):        # never end an act with a button held (WP7.63)
            before, cleared = self.facts()
        not_run = 0                  # the model's actions an act's stop left unrun (WP7.48)
        stopper = None
        if stop is not None:
            if cut_from is None:
                cut_from = index + 1
            not_run = len({r for _, r in buttons[cut_from:]} - {r for _, r in buttons[:cut_from]})
            last = next((t for t in reversed(timeline) if not isinstance(t, PagedRun)), None)
            stopper = (last or (timeline[-1] if timeline else None), item_start, before)
        last_item = timeline[-1] if timeline else None
        if type(last_item) is WalkRun and last_item.target_note:
            # The act ended with a walk that stopped beside a tile that cannot be stood on: what that
            # tile is (an earlier block's note is about an earlier move). A later press that ran
            # (an A at a sign, say) says what came of it instead.
            note, note_tile = last_item.target_note, last_item.target
        auto_records: list[PressRecord] = []
        auto: dict[str, Any] | None = None
        if auto_advance_text:
            done_before = len(log.done)
            before, auto, auto_records, cleared = self._auto_advance(before, cleared, log, settles)
            unreadable += auto.pop("unresolved")
            if early is not None:      # the presses that closed a sign's text before a detour come first
                auto0, auto0_records, done_before = early
                auto_records = auto0_records + auto_records
                auto["presses"] = len(auto_records)
                auto["on"] = auto0["on"] + auto["on"]
        if block_note is not None and note is block_note[0] \
                and (before.snapshot.map_group, before.snapshot.map_num) == block_note[1] \
                and object_at(self.bridge, self.profile, *block_note[2]) is None:
            # WP7.94 (item 168): the one a block's note names is gone by the act's end (an item ball taken, someone who
            # walked off or was taken away by a script): "is in the way" is no longer so. ``is``: the very note the
            # block wrote, not another that came after it.
            note = _advice_followed(note)
        if note is not None and STRENGTH_OFF in note and self._strength_now():
            # Item 174 (Qwen 4 T20828): a press into a boulder said "Strength is not in use here", then the same act used
            # STRENGTH from the Pokémon list; the note was the act's last word and read as the state at its end.
            note = note.replace(STRENGTH_OFF + " Face it and press A to check it.", STRENGTH_NOW_ON).replace(STRENGTH_OFF, STRENGTH_NOW_ON)
        seen = log.finish(before.mode_state)
        self.last_occurrences = log.occurrences()     # every box of the act, kept or not (WP8.52)
        for o in self.last_occurrences:     # frames counted from the act's start: a loaded state keeps no count
            if o.get("frame") is not None:
                o["frame"] -= start_frame
        for t in tests:       # a test stopped by a trainer's speech: the text paged after it led into the battle
            if t.ended == "stopped" and before.mode == BATTLE:
                t.battle = True
        self.last_text_modes = dict(log.modes)
        self.last_final_box = final_box(before.mode_state)
        if watching:
            self._report_end(before.mode_state)
            self._reported = None
        if auto is not None:      # texts the auto presses paged past (the box open when they began, too)
            auto["boxes"] = len(log.done) - done_before if auto_records else 0
            # the texts the model is shown; the feedback counts these (less those a paging before an item counted)
            auto["listed"] = max(0, len(seen) - counted)
        frames = self.bridge.frame_count() - start_frame
        paged_records = [r for p in pagings for r in p.records]
        ordered = _in_order(records, pagings)       # the act's presses and the text paged between them, in order
        all_records = ordered + auto_records
        details = {
            "settles": [[s.how, s.frames] for s in settles],
            "cap_hits": [{"press": r.index, "button": r.button.value, "detail": r.settle.mode.detail,
                          "why": r.settle.mode.debug.get("why")} for r in records if r.settle.how == "cap"]
                        + ([{"press": None, "button": None, "detail": first.mode.detail,
                             "why": first.mode.debug.get("why")}] if first.how == "cap" else [])
                        + [{"press": None, "button": r.button.value, "detail": r.settle.mode.detail,
                            "why": r.settle.mode.debug.get("why"), "auto": r.index}
                           for r in paged_records + auto_records if r.settle.how == "cap"],
            "quiet": [r.index for r in records if r.settle.how == "quiet"],
            **({"walks": [w.to_json() for w in walks]} if walks else {}),
            **({"detours": [d.to_json() for d in detours]} if detours else {}),
            **({"chooses": [c.to_json() for c in chooses]} if chooses else {}),
            **({"types": [t.to_json() for t in types]} if types else {}),
            **({"turns": [t.to_json() for t in turns]} if turns else {}),
            **({"tests": [t.to_json() for t in tests]} if tests else {}),
            **({"not_used": [{"press": r.index, "auto": r.auto, "why": not_used_cause(r)}
                             for r in all_records if not_used_cause(r)]}
               if any(not_used_cause(r) for r in all_records) else {}),
            **({"foe_turn": [dict(d, press=r.index, kind=kind) for r in all_records
                             for kind, pre in (("item", PASSED_FOE_ITEM), ("dragged", PASSED_DRAGGED))
                             for d in foe_events(r, pre)]}
               if any(p.startswith((PASSED_FOE_ITEM, PASSED_DRAGGED)) for r in all_records for p in r.passed)
               else {}),
            "rows": [r.row for r in records],
            "events": [r.stop for r in records],
            "skipped_after_block": skipped,
            **({"not_run": not_run} if not_run else {}),
            **({"went_on": went_on} if went_on else {}),
            **({"paged_before": [p.to_json() for p in pagings]} if pagings else {}),
            "facts_unresolved": unreadable,
            "seen_text_dropped": log.dropped,
        }
        if auto is not None:
            details["auto_advance"] = auto
        e = before.snapshot
        self._end = (e.map_group, e.map_num, e.x, e.y)
        back = self._way_back(all_records, before)
        if back:
            note = f"{note} {back}" if note else back
        feedback = describe(records, buttons, presses, start_facts, before, first, auto_records, auto,
                            timeline=timeline)
        moved = _script_moved_sentence(all_records, before, self._climbed)
        if moved:
            feedback += " " + moved
        ground = self.ground.end([f"{f.snapshot.map_group}.{f.snapshot.map_num}" for r in all_records
                                  for f in (r.before, r.after)], before.mode_state)
        if ground:
            feedback += " " + ground        # WP7.65
        refused = next((t for t in map(_refusal_sentence, detours) if t), None)
        if refused:                  # only with walk_around on: without it no detour is considered
            feedback += " " + refused
        for sentence in _over_stop_sentences(walks + [d for d in detours if d.ended != "refused"]):
            feedback += " " + sentence
        for sentence in _ledge_sentences(walks + detours, before.location):
            feedback += " " + sentence
        for sentence in _slide_sentences(walks + detours):
            feedback += " " + sentence
        for sentence in _slope_sentences(records, walks + detours):
            feedback += " " + sentence
        if walks and walks[-1].ended == "surf":
            feedback += " " + SURF_HINT      # WP7.64
        for sentence in self._same_answer_sentences(sent):
            feedback += " " + sentence
        again = _cut_short_sentence(walks, auto_records, before, self._random_encounter)
        if again:
            feedback += " " + again
        unused = _no_effect_sentence(seen, all_records, start_facts, before, self._item_in_use)
        if unused:
            feedback += " " + unused
        ball = _ball_sentence(seen, all_records, start_facts)
        if ball:
            feedback, ball = _fled_after_ball(feedback, ball)
        for sentence in (_menu_message_sentence(paged_records + auto_records), ball, _stat_item_sentence(all_records),
                         *_field_move_sentences(all_records)):
            if sentence:
                feedback += " " + sentence
        watch1 = read_watch(self.bridge, self.profile)
        ride = elevator_sentence(self.bridge, self.profile, watch0, watch1,
                                 lambda g, n: place_label(self.profile.map_name(g, n)))
        for sentence in ([ride] if ride else []) + pc_sentences(self.bridge, self.profile, watch0, watch1):
            feedback += " " + sentence
        gone = _cleared_sentences(clear0, read_clearables(self.bridge, self.profile), before)
        for sentence in gone:          # WP7.66: a tree cut, a rock smashed
            feedback += " " + sentence
        if gone:
            details["cleared"] = gone
        if dark0 and before.mode_state.mode == OVERWORLD and not flash_level(self.bridge, self.profile) \
                and (start_facts.snapshot.map_group, start_facts.snapshot.map_num) == (e.map_group, e.map_num):
            feedback += " " + LIT_SENTENCE        # WP7.92 (item 157)
            details["lit"] = True
        if chooses and chooses[-1].cut and chooses[-1].ended == "chosen":
            feedback += " " + _cut_sentence(chooses[-1], before)
        elif not_run and stopper is not None:
            done_runs = {r for _, r in buttons[:cut_from]}
            first = next(b for b, r in buttons[cut_from:] if r not in done_runs)
            left = _not_run_sentence(stop, *stopper, before, not_run, first)
            if left:
                feedback += " " + left
        replayed = _replay_feedback(feedback, start_facts, all_records, before)      # WP7.75
        if replayed is not None:
            feedback, note = replayed, None
            details["quest_log"] = True
        result = ActResult(
            executed=tuple(ran),
            requested=len(buttons),
            stop_event=stop,
            feedback=feedback,
            frames=frames,
            settle_capped=any(st.how == "cap" for st in settles),
            seen_text=seen,
            details=details,
            blocked_note=note,
            explore=explores[0].summary() if explores else None,
            claim_test=tests[0].summary() if tests else None,
            journey=journey_of(walks),
            # ``reflect`` is the adapter's to set (adapter.py, "When to ask for a reflection").
        )
        return result, details, all_records

    def _auto_advance(self, before: Facts, cleared: bool, log: TextLog, settles: list[Settle]
                      ) -> tuple[Facts, dict[str, Any], list[PressRecord], bool]:
        """Press A while the settled screen is plain text (``auto_stop``), up to ``AUTO_CAP``
        presses. Every press is sampled into ``log`` and settled like a model press; its
        settle is appended to ``settles``. Returns the last facts, the ``auto_advance``
        details, the records and whether the last facts were readable."""
        records: list[PressRecord] = []
        unresolved = 0
        signs: set[tuple] = set()
        ways: list[str] = []
        while True:
            how = self.last_settle.how if self.last_settle is not None else "cap"
            ended = auto_stop(before.mode_state, how, cleared)
            if ended is not None:
                break
            sign = self._sign_box(before)
            if sign is not None and sign in signs:
                ended = "sign_again"          # WP7.82: the slope rolled the bicycle into it again
                ways = self._slope_ways(before)
                break
            signs.add(sign)
            if len(records) >= AUTO_CAP:
                ended = "limit"
                break
            printed_before = log.boxes
            self._before_press(before.mode_state, Button.A, auto=True)
            self.press(Button.A, log)
            st = self.settle(log)
            settles.append(st)
            after, cleared = self.facts()
            unresolved += 0 if cleared else 1
            printed = log.boxes > printed_before
            event, row = decide(View.of(before), View.of(after), Button.A, printed=printed, changed=False)
            records.append(PressRecord(len(records), Button.A, -1, before, after, st, printed, False, "changed",
                                       event, row, auto=True, passed=self._take_passed()))
            before = after
        auto = {
            "presses": len(records),
            "boxes": 0,           # filled in by run() once the seen texts are final
            "ended": ended,
            "detail": before.mode_state.detail,
            "on": [r.before.mode_state.detail for r in records],
            "unresolved": unresolved,
        }
        if ended == "sign_again":
            auto["ways"] = ways
        return before, auto, records, cleared

    def _sign_box(self, f: Facts) -> tuple | None:
        """The box of a sign the player moved into, as (tile, text), when the player is on a slope of Cycling Road; else
        None. There the bicycle rolls into the sign below it again as soon as its text closes (Terra T24409, T24420, ...:
        Route 17's sign (12,53) read 40 times in one act, eight times over)."""
        ms = f.mode_state
        if ms.mode == BATTLE or ms.detail != "dialog" or not ms.text or \
                self.bridge.read8(self.profile.symbol("sMsgBoxIsCancelable")) != 1:
            return None
        s = f.snapshot
        if FieldGrid(self.bridge, self.profile, s.x, s.y, 1, 1).behavior(s.x, s.y) not in _behaviors(_field_tables(self.profile)).pull_down:
            return None
        return _facing_tile(f), ms.text

    def _slope_ways(self, f: Facts) -> list[str]:
        """The sideways presses that move the bicycle off its slope tile (``pathfind.slope_press``): with a sign's text
        open they close it and take it to the next lane."""
        from harness.gen3.pathfind import read_terrain, slope_press
        terrain, at = read_terrain(self.bridge, self.profile), (f.snapshot.x, f.snapshot.y)
        level = FieldGrid(self.bridge, self.profile, *at, 1, 1).player_elevation
        moves = {d: slope_press(terrain, at, level, d) for d in ("left", "right")}
        return [d.upper() for d, m in moves.items() if m and m.reached != at]

    # -- what a press did, beyond the stop policy (see "Feedback line") -----------------

    def _mark(self, r: PressRecord) -> None:
        """Note on a model or walk press what the feedback needs beyond its facts: whether it
        entered a map left in this act or the two before (``back``), and the sign it read by
        walking into it (``sign``: a direction press that opened a dialog with the game's
        walked-into-a-sign flag ``sMsgBoxIsCancelable`` set, which only ``SetWalkingIntoSignVars``
        sets and every new script clears). Reads one byte; never steps."""
        if r.slide is None and self._trail is not None:
            r.slide = self._take_slide()
        sb, sa = r.before.snapshot, r.after.snapshot
        here, there = (sb.map_group, sb.map_num), (sa.map_group, sa.map_num)
        if here != there:
            # By map and part (WP7.64): coming back into another part of a map just left is not "the place you just
            # left" (terra T3442, T3646: Silph Co. - 3F's other part, through the elevator)
            left = self._left.get((there, getattr(r.after, "part", None)))
            r.back = left is not None and self._acts - left[0] <= 2 or self._same_ground_left(there, (sa.x, sa.y))
            self._left[(here, getattr(r.before, "part", None))] = (self._acts, (sb.x, sb.y))
            if r.button in DIRECTIONS and getattr(self, "_fell", None) is not None:
                r.fell = self._fell          # WP7.78
            return
        if r.button in DIRECTIONS and (sa.x, sa.y) != (sb.x, sb.y) and abs(sa.x - sb.x) + abs(sa.y - sb.y) > 2:
            dx, dy = DIRECTIONS[r.button]
            to = (sb.x + dx, sb.y + dy)
            if self._pad_lead(r.after, to) == (sa.x, sa.y):
                r.pad = (to, (sa.x, sa.y))     # a warp pad of this map (WP7.64)
        if r.button in DIRECTIONS and r.before.mode_state.mode == OVERWORLD and \
                r.after.mode_state.mode != OVERWORLD and r.after.mode_state.detail == "dialog" and \
                self.bridge.read8(self.profile.symbol("sMsgBoxIsCancelable")) == 1:
            r.sign = _facing_tile(r.after)

    def _same_ground_left(self, there: tuple[int, int], at: tuple[int, int]) -> bool:
        """Whether the ground of map ``there`` the player stands on at ``at`` is the one left in this act or the two
        before, whatever its part was called then (WP7.77: a boulder pushed before leaving had split Victory Road
        2F's part under another name, and coming back by the same stairs was not "the place you just left", Terra
        T8069)."""
        recent = [tile for (m, _), (act, tile) in self._left.items() if m == there and self._acts - act <= 2]
        if not recent:
            return False
        if at in recent:
            return True
        book = getattr(self.memory, "parts", None) if getattr(self, "places", None) is not None else None
        raw = book.raw(f"{there[0]}.{there[1]}") if book is not None and hasattr(book, "raw") else None
        now = raw.near(at) if raw is not None else None
        return now is not None and any(raw.near(tile) == now for tile in recent)

    def _way_back(self, records: list[PressRecord], end: Facts) -> str | None:
        """When the act ended just after a map change, with the player where it left them: the
        press that goes straight back (``tilemap.way_back``), or None."""
        self.repeat_note = None
        last = next((r for r in reversed(records)
                     if (r.before.snapshot.map_group, r.before.snapshot.map_num)
                     != (r.after.snapshot.map_group, r.after.snapshot.map_num)), None)
        if last is None or end.mode_state.mode != OVERWORLD:
            return None
        a, e = last.after.snapshot, end.snapshot
        if (a.map_group, a.map_num, a.x, a.y) != (e.map_group, e.map_num, e.x, e.y):
            return None
        b = last.before.snapshot
        # the place left with its part, as the Location line named it there (WP7.49)
        found = way_back_exit(self.bridge, self.profile, (b.map_group, b.map_num),
                              getattr(last.before, "place", last.before.location), end.mode_state)
        if found is None:
            return self._edge_repeats(last, end)
        text, tile, words = found
        memory = self.memory
        used = memory.exit_at(f"{e.map_group}.{e.map_num}", tile) if memory is not None else None
        if used is None:
            return text
        recent = used.recent(memory.acts)
        if len(recent) >= REPEAT_PASSES:
            passage = _passage_words(memory, last, words)
            noun = passage.replace("this ", "the ", 1).replace("these ", "the ", 1)
            here, there = end.location, last.before.location
            if noun == "the door":           # the place with the door (outside) first, either way
                ends = (here, there) if words == "this door" else (there, here)
            else:
                ends = tuple(sorted((here, there)))
            span = memory.acts - recent[0] + 1
            text = (f"You have gone through {noun} between {ends[0]} and {ends[1]} "
                    f"{len(recent)} times in the last {span} turns.")
            self.repeat_note = (text, tuple(tile))
            return text
        # Standing on stairs or an entrance that warps when walked onto, the way back (a step off and
        # back on) is not on the map however often it was used: kept (WP7.48; the memory may be another
        # model's, inherited with a save).
        return text if used.uses <= WAY_BACK_USES or words == STAND_ON_WORDS else None

    def _edge_repeats(self, last: PressRecord, end: Facts) -> str | None:
        """After a map change over a map's edge (no warp leads back): from the third crossing between the
        two places within the last ``REPEAT_WINDOW`` acts, the count, in the words of the door's ("You
        have crossed the edge between Route 3 and Route 4 6 times in the last 9 turns."), else None
        (WP7.42: the Route 3 and Route 4 edge was crossed about 35 times in the Qwen3.8 Flash game of
        Dec 3, 2026 with no word of it, while doors had the count). The crossings are the passes the
        memory holds on the edge tiles of the place entered that lead to, or came from, the place left;
        the names come in alphabetical order, so the sentence is the same both ways."""
        memory = self.memory
        if memory is None:
            return None
        b, e = last.before.snapshot, end.snapshot
        old, new = f"{b.map_group}.{b.map_num}", f"{e.map_group}.{e.map_num}"
        m = memory.maps.get(new)
        if m is None:
            return None
        edges = [(t, x) for t, x in m.exits.items() if x.kind == K_EDGE
                 and old in (x.leads_key if x.used else None, x.came_key)]
        here = memory.exit_at(new, (e.x, e.y))
        if here is None or here.kind != K_EDGE or all(t != (e.x, e.y) for t, _ in edges):
            return None              # not standing where the edge brought the player in
        recent = sorted({a for _, x in edges for a in x.recent(memory.acts)})
        if len(recent) < REPEAT_PASSES:
            return None
        ends = sorted((end.location, last.before.location))
        span = memory.acts - recent[0] + 1
        text = (f"You have crossed the edge between {ends[0]} and {ends[1]} "
                f"{len(recent)} times in the last {span} turns.")
        self.repeat_note = (text, (e.x, e.y))
        return text

    @property
    def memory(self) -> "Explorer | None":
        """The exploration memory the place guide reads (the adapter's), or None without one."""
        return self.places.explorer if self.places is not None else None

    def _terrain(self) -> "pathfind.GridTerrain":
        """``pathfind.read_terrain``, kept to the ground seen while the place is dark (WP7.62: the flash level
        read now, the tiles from the exploration memory, ``Explorer.dark_seen``)."""
        terrain = pathfind.read_terrain(self.bridge, self.profile)
        memory = self.memory
        if memory is not None and flash_level(self.bridge, self.profile):
            g, n = terrain.map_id
            terrain.seen = memory.dark_seen(f"{g}.{n}", True) | {terrain.player}
        return terrain

    def _sign_reads(self, map_id: tuple[int, int]) -> dict[tuple[int, int], int]:
        """How many times each sign of map ``map_id`` has been read, as the memory counts it
        (``MapMemory.sign_reads``), or {} without a memory."""
        mem = self.memory
        m = mem.maps.get(f"{map_id[0]}.{map_id[1]}") if mem is not None else None
        return {} if m is None else {t: r.reads for t, r in m.sign_reads.items()}

    def _same_answer_sentences(self, sent: list[tuple[WalkRun, WalkTo | GoTo, str]]) -> list[str]:
        """For each walk_to and go_to of the act that pressed nothing and failed with the answer it had
        the last time or times it was sent on this map (``Explorer.walk_answer``): "The same answer as the
        last 3 times you sent {"walk_to": [25, 21]} here." (WP7.39: "No way to (25,21) was found from
        here ..." came 18 times in T2609 to 3028 with no word that it was the same, while signs, doors
        and people got one). A walk that pressed something or got there forgets the answer; one sent while
        the player was not free counts for nothing."""
        memory = self.memory
        if memory is None:
            return []
        out = []
        for w, action, key in sent:
            if w.ended == "not_free":
                continue
            failed = not w.records and w.ended in ("no_way", "off_map", "refused", "dark")
            what = (json.dumps({"go_to": action.place}, ensure_ascii=False) if isinstance(action, GoTo)
                    else json.dumps({"walk_to": [action.x, action.y]}))
            n = memory.walk_answer(key, what, _walk_phrase(w) if failed else None)
            if n == 1:
                out.append(f"The same answer as the last time you sent {what} here.")
            elif n > 1:
                out.append(f"The same answer as the last {n} times you sent {what} here.")
        return out

    # -- walking (the pathfinder) ----------------------------------------------------

    def _standing(self, facts: Facts) -> dict[int, tuple[tuple[int, int], tuple[int, int]]]:
        """Object slot -> (the tile it stands on, or is stepping onto: the one the game's A looks at,
        ``GetObjectEventIdByPosition``; the tile it is stepping off, else the same); {} away from the field."""
        if facts.mode_state.mode != OVERWORLD:
            return {}
        return {b.slot: (b.current, b.previous) for b in pathfind.read_bodies(self.bridge, self.profile)[0]}

    def _stepped_note(self, note: str | None, facts: Facts, earlier: dict, stood: dict) -> str | None:
        """``note`` (``facing_note``'s, after an A that did nothing) made true for people who walk about (WP7.80, item
        81). In Terra's game (T22617) BLACK BELT HUGH was stepping onto (12,64) as A went out at (13,64) and came back
        while the press ran: "Nothing to interact with: the tile in front of you, (13,64), is BLACK BELT HUGH
        (fighter)." ``stood``: where each stood as A was pressed; ``earlier``: as the press before it was."""
        tm = read_tilemap(self.bridge, self.profile, facts.mode_state) if note is not None else None
        tile = _facing_tile(facts)
        if tm is None or tile is None:
            return note
        now = self._standing(facts)

        def who(at: tuple[int, int]) -> str | None:
            thing = next((t for t in tm.things if (t.x, t.y) == at and t.category != "thing"), None)
            return _person_words(thing, self._names(), "a") if thing is not None else None

        t = f"({tile[0]},{tile[1]})"
        for slot, (at, _) in now.items():
            was = stood.get(slot, (None,))[0]
            if at == tile and was is not None and was != tile and who(at):
                return (f"Nobody was on the tile in front of you, {t}, when A was pressed: {who(at)} has only just "
                        f"stepped onto it from ({was[0]},{was[1]}).")
        if any(at == tile for at, _ in now.values()):
            return note
        for slot, (at, _) in now.items():
            off = stood.get(slot)
            if off is not None and off[0] != tile and tile in (off[1], *earlier.get(slot, ())) and who(at):
                name = who(at)
                return (f"{note} {name[0].upper()}{name[1:]} was on it and had stepped off before A was pressed, to "
                        f"({at[0]},{at[1]}) now.")
        return note

    def _blocked_note(self, button: Button, facts: Facts) -> str | None:
        """What is in the way of ``button`` from where the player stands (``tilemap.blocked_note``). Water on foot,
        when the party can Surf, adds how (WP7.64: "You face it now: press A to Surf."). The notes WP7.69 added here
        (someone on a surfer's shore tile, a boulder with Strength not in use, a waterfall) are the text map's own
        since WP7.72; the press's trail tells it whether a waterfall's current pushed the player back."""
        dx, dy = DIRECTIONS.get(button, (0, 0))
        tile = (facts.snapshot.x + dx, facts.snapshot.y + dy)
        note = blocked_note(self.bridge, self.profile, button.value.lower(), facts.mode_state, names=self._names(),
                            entered=bool(dx or dy) and tile in (self._last_trail or ()))
        if note is not None and note.startswith("Water is in the way") and surf_usable(facts):
            g = FieldGrid(self.bridge, self.profile, tile[0], tile[1], 1, 1)
            note += SURF_PRESS if g.surf_starts(*tile) else NO_SURF       # WP7.82: Cycling Road's water
        if note is not None and note.startswith("A waterfall ") and button is Button.UP:
            # WP7.78: pushed back, the player faces down, so A (and the WATERFALL move) does nothing there until a
            # step UP brings them to it again (IsPlayerSurfingNorth; Terra T19773 to T19779, T21954)
            if facts.snapshot.facing == "down":
                note += " You face down now, away from it."
            if waterfall_usable(facts):
                note += " To go up it, move DOWN, then UP, then press A to use Waterfall."
        again = self._regrown(facts, tile) if (dx or dy) else None
        if note is not None and again:
            note += " " + again
        return note

    def _regrown(self, facts: Facts, tile: tuple[int, int]) -> str | None:
        """The memory's sentence on a tree cut (a rock smashed) at ``tile`` before that stands again
        (``Explorer.regrown``, WP7.66), or None."""
        memory = self.memory
        if memory is None or not hasattr(memory, "regrown"):
            return None
        s = facts.snapshot
        return memory.regrown(f"{s.map_group}.{s.map_num}", tile)

    def _names(self) -> dict[int, str] | None:
        """``person_names()``, or None when nobody set it."""
        return self.person_names() if self.person_names is not None else None

    def walk_press(self, button: Button, log: TextLog) -> None:
        """One press of a walk. A separate method so that a test can check each step."""
        self.press(button, log)

    def _walk_step(self, walk: WalkRun, index: int, button: Button, before: Facts, log: TextLog,
                   settles: list[Settle], records: list[PressRecord]) -> tuple[Facts, bool, str | None]:
        """Press one direction of a walk, settle and judge it as any press. Returns the new
        facts, whether they were readable and the stop policy's event. With ``_keep_next`` set (a ``hold``
        step of a ride on a Cycling Road slope) the button may stay held and nothing settles (WP7.63)."""
        boxes = log.boxes
        self.walk_press(button, log)
        self._keep_next = False
        if self._kept is not None:
            st = Settle("held", 0, self.mode())
        else:
            st = self.settle(log)
        settles.append(st)
        after, cleared = self.facts()
        walk.unreadable += 0 if cleared else 1
        printed = log.boxes > boxes
        slid = self._take_slide()
        ride = self._take_ride(after)
        roll = _ride_roll(ride) if ride is not None else None
        event, row = decide(View.of(before), View.of(after), button, printed=printed, changed=False,
                            slid=slid is not None or roll is not None)
        record = PressRecord(index, button, walk.run, before, after, st, printed, False, "changed",
                             event, row, walk=walk.number, passed=self._take_passed(), slide=slid,
                             push=self._take_push(), ledge=self._over_ledge(), roll=roll, ride=ride)
        self._mark(record)
        records.append(record)
        walk.records.append(record)
        s = after.snapshot
        walk.end, walk.facing = (s.x, s.y), s.facing
        walk.blocked_note = self._blocked_note(button, after) if event == BLOCKED else None
        return after, cleared, event

    def _avoid(self, walk: WalkRun, terrain: "pathfind.Terrain", snapshot) -> None:
        """What the walk's plans keep off where they can (see "Stops and people off the screen"):
        the memory's stops in force on this map, and the map's objects not loaded now."""
        memory = self.memory
        key = f"{snapshot.map_group}.{snapshot.map_num}"
        walk.stops = tuple(memory.active_stops(key)) if memory is not None else ()
        terrain.soft = pathfind.read_unloaded(self.bridge, self.profile)
        walk.unloaded = len(terrain.soft)

    def _plan(self, walk: WalkRun, terrain: "pathfind.Terrain", start: tuple[int, int], level: int,
              snapshot) -> "pathfind.Route | None":
        """The plan for a walk (``pathfind.plan_avoiding``): any way for a ``walk_to``; for a detour
        (``walk.jumps`` set) one that jumps a ledge only where the straight run would have. Notes
        the first stop a plan of the walk had to cross. The walk's ``closed`` tiles are kept off at every level."""
        bodies = terrain.bodies
        if walk.closed:
            terrain.bodies = bodies + tuple(pathfind.Body(t, t, 0, CLOSED_SLOT) for t in walk.closed)
        try:
            if walk.plain:
                soft, terrain.soft = terrain.soft, ()
                planned = pathfind.plan_avoiding(terrain, start, level, walk.aim, (), jumps=walk.jumps)
                terrain.soft = soft
            else:
                planned = pathfind.plan_avoiding(terrain, start, level, walk.aim, walk.stops, jumps=walk.jumps)
        finally:
            terrain.bodies = bodies
        walk.avoided = planned.avoided
        route = planned.route
        if route is not None and route.kind == "warp" and getattr(walk, "approach", False) and route.steps:
            # A claim's test stands where an exit is used from and does not use it (WP8.49): a walk onto an
            # exit mat or side stairs ends with the press that warps, which is left out.
            route = pathfind.Route("arrive", route.stand, route.stand, route.steps[:-1], grass=route.grass)
            planned = pathfind.Planned(route, planned.avoided)
        over = pathfind.crossed(planned.route, walk.stops)
        if over is not None and walk.over_stop is None:
            walk.over_stop = over
            memory = self.memory
            if memory is not None:
                walk.over_stop_words = memory.stop_words(f"{snapshot.map_group}.{snapshot.map_num}", over)
        return planned.route

    def _closed_gate(self, terrain) -> list[tuple[int, int]]:
        """The current map's tiles blocked now that its layout in the ROM has open (``ground.changes``; WP7.74):
        ground a script closed, such as Victory Road's switch gates. Empty when they cannot be read."""
        try:
            from harness.gen3.ground import changes, read_ground
            from harness.gen3.parts import _ground
            live = read_ground(self.bridge, self.profile)
            if live is None:
                return []
            rom = _ground(self.bridge, self.profile, live.key)
            if rom is None:
                return []
            return changes(rom[0].grid.blocks, live.rows)[1]
        except Exception:  # noqa: BLE001 - a made-up bridge (tests)
            return []

    def _moves_of(self, slot: int) -> str | None:
        """``tilemap.moving_words`` of object slot ``slot`` (WP7.76), or None."""
        from harness.gen3.tilemap import OBJ_MOVEMENT_TYPE, moving_words
        if not 0 <= slot < OBJECT_EVENTS_COUNT:
            return None
        raw = self.bridge.read_range(self.profile.symbol("gObjectEvents") + slot * OBJECT_EVENT_SIZE, OBJECT_EVENT_SIZE)
        return moving_words(raw[OBJ_MOVEMENT_TYPE]) if raw[OBJ_FLAGS0] & 1 else None

    def _movers(self, terrain) -> list["pathfind.Body"]:
        """The bodies of ``terrain`` (people loaded now) whose movement type takes them off their tile (WP7.76)."""
        return [b for b in terrain.bodies if b.slot >= 0 and self._moves_of(b.slot)]

    def _only_movers_close(self, terrain, start, level, targets, stops) -> bool:
        """The way on to one of ``targets`` exists but for people who walk about (item 135): it is closed for the moment, and
        a swim is not the way on. On Route 13 (Terra T30001, T30003) a picnicker who wanders about stood in a gap one tile
        wide; the walk, on a way used 46 times, planned again, found none, and said "the way toward Route 14 goes on over
        the water at (63,13)" twice."""
        movers = self._movers(terrain)
        if not movers:
            return False
        if any(pathfind.plan_avoiding(terrain, start, level, t, stops).route is not None for t in targets):
            # WP7.92 (item 156): a way there with everyone where they stand, so nobody closes it: Pallet Town's south
            # edge is water, the plan to it stands at its shore, and a go_to that wants to stand on it was told "the way
            # opens if any one of these is gone" of two people far from it instead of going to the shore to Surf
            return False
        saved = terrain.bodies
        try:
            terrain.bodies = tuple(b for b in saved if b not in movers)
            return any(pathfind.plan_avoiding(terrain, start, level, t, stops).route is not None for t in targets)
        finally:
            terrain.bodies = saved

    def _await_movers(self, walk: WalkRun, terrain, start, targets, log: TextLog, settles: list[Settle]) -> bool:
        """Let time pass, no key held, until those who walk about and alone close the way (``_only_movers_close``) have
        stepped off it, at most ``MOVER_WAIT_FRAMES`` (item 135): a walk that is refused presses nothing, so the game would
        stand still and the same walk sent again would meet them on the same tile. True when a way is there now;
        ``terrain`` then holds the people as they stand. Nothing is stepped when nobody who walks about closes the way."""
        if type(walk) not in (WalkRun, GoRun):
            return False
        _, level = pathfind.read_bodies(self.bridge, self.profile)
        if not self._only_movers_close(terrain, start, level, targets, walk.stops):
            return False
        for n in range(1, MOVER_WAIT_FRAMES + 1):
            self.settled = False
            ms = self._step([], log)
            walk.waited += 1
            if ms.mode != OVERWORLD or not ms.idle:
                break                                  # a trainer saw the player, a scene began: the caller reads on
            if n % MOVER_WAIT_LOOK:
                continue
            terrain.bodies, _ = pathfind.read_bodies(self.bridge, self.profile)
            if any(pathfind.plan_avoiding(terrain, start, level, t, walk.stops).route is not None for t in targets):
                settles.append(self.settle(log))
                return True
        settles.append(self.settle(log))
        terrain.bodies, _ = pathfind.read_bodies(self.bridge, self.profile)
        return False

    def _mover_words(self, b: "pathfind.Body") -> str:
        """``a person (fighter) who walks left and right stands on (14,64) now``, or ``... is stepping from (14,64) onto
        (15,64) now`` while they hold both tiles (a step under way: the planner keeps off both)."""
        words = on_tile_words(object_at(self.bridge, self.profile, *b.current), b.current, self._moves_of(b.slot))
        if b.previous != b.current and words.endswith(" now"):
            (px, py), (x, y) = b.previous, b.current
            words = words.replace(f" stands on ({x},{y}) now", f" is stepping from ({px},{py}) onto ({x},{y}) now")
        return words

    def _mover_in_way(self, terrain, start, level, end, jumps) -> str | None:
        """For a way around that found none (``_detour``): when a way around would be found with the people who walk
        about (``_movers``) away, what closes it now, in ``_mover_words``; the one whose absence alone opens it, else
        the first; None otherwise (WP7.76: Terra T16155, Kindle Road, where a Black Belt who walks left and right was
        stepping into (13,64), read "the only way to (13,63) ... jumps a ledge these presses would not have jumped",
        and the model took the tile for a ledge)."""
        movers = self._movers(terrain)
        if not movers:
            return None
        saved = terrain.bodies
        try:
            terrain.bodies = tuple(b for b in saved if b not in movers)
            if pathfind.plan_around(terrain, start, level, end, jumps) is None:
                return None
            for b in movers:
                terrain.bodies = tuple(o for o in saved if o is not b)
                if pathfind.plan_around(terrain, start, level, end, jumps) is not None:
                    return self._mover_words(b)
            return self._mover_words(movers[0])
        finally:
            terrain.bodies = saved

    def _surf_why(self, walk, terrain, start, level, aim=None) -> "pathfind.NoWay | None":
        """For a walk by Surf whose replan found no way: ``NoWay("people", ...)`` naming who closes the way to the
        shore now when ``pathfind.surf_route`` finds it with the people away (WP7.76), else None. ``aim``: the tile
        meant, when it is not the walk's own (a go_to's exit, before one is chosen)."""
        saved, aim = terrain.bodies, walk.aim if aim is None else aim
        try:
            terrain.bodies = ()
            if pathfind.surf_route(terrain, start, level, aim, walk.stops) is None:
                return None
            alone = []
            for b in saved:
                terrain.bodies = tuple(o for o in saved if o is not b)
                if pathfind.surf_route(terrain, start, level, aim, walk.stops) is not None:
                    alone.append(b)
        finally:
            terrain.bodies = saved
        if not alone:
            return pathfind.NoWay("people")
        words = tuple(on_tile_words(object_at(self.bridge, self.profile, *b.current), b.current,
                                    self._moves_of(b.slot)) for b in alone[:pathfind.MAX_BLOCKERS])
        if len(alone) == 1:
            return pathfind.NoWay("people", alone[0].current,
                                  words=(f"{words[0].replace(' stands on ', ' at ', 1).removesuffix(' now')} is in the "
                                         "way now",))
        return pathfind.NoWay("people", alone[0].current, blockers=tuple(b.current for b in alone[:len(words)]),
                              words=words)

    def _why(self, terrain: "pathfind.Terrain", start: tuple[int, int], elevation: int,
             target: tuple[int, int], facts: Facts | None = None) -> "pathfind.NoWay":
        """``pathfind.why_no_way`` with each single blocker named as the game shows it (WP7.66): a
        small tree, a cracked rock or a boulder (``clue_watch.BLOCKER_THINGS``, which a field move clears)
        first, then the others in the planner's order, at most ``pathfind.MAX_BLOCKERS``."""
        why = pathfind.why_no_way(terrain, start, elevation, target)
        if why.reason in ("closed_off", "not_standable"):
            across = _across_counter(terrain, start, elevation, target)
            if across is not None:
                return across
        if why.reason in ("closed_off", "not_standable") and getattr(terrain, "waterfalls", None):
            # WP7.78: a waterfall on the only way, swum from here or from the shore (Terra T19770, T21953)
            over = pathfind.through(terrain, start, elevation, target, "waterfall")
            if not over and facts is not None and not _surfing(facts) and surf_usable(facts):
                alt = pathfind.with_surf(terrain)
                over = pathfind.through(alt, start, elevation, target, "waterfall") if alt is not None else ()
            if over:
                return pathfind.NoWay("waterfall", over[0], words=(
                    (WATERFALL_HINT,) if facts is not None and waterfall_usable(facts) else ()))
        if why.reason in ("boulder", "people", "closed_off"):
            gate = self._closed_gate(terrain)
            if gate and pathfind.opens_way(terrain, start, elevation, target, gate):
                # name only the stretches that open the way by themselves (the review of Dec 12, 2026: Victory Road
                # 2F's two barriers are separate; crossing one had named both), all of them if none does alone
                from harness.gen3.ground import _runs
                runs = _runs(gate)
                alone = [t for run in runs if pathfind.opens_way(terrain, start, elevation, target, run) for t in run]
                why = _replace(why, gate=tuple(alone or gate))
        fixed = {b.current: b.gfx for b in pathfind.fixed_bodies(terrain)}
        pushes = {t: (stand, d) for t, stand, d in why.pushes} if why.pushes and self._strength_now() else {}

        def what_on(tile):
            try:
                what = object_at(self.bridge, self.profile, *tile)
                if what is None and fixed.get(tile, -1) >= 0:      # a tree or rock off the screen: its template
                    what = object_word(self.bridge, self.profile, fixed[tile])
            except Exception:          # a made-up bridge (tests)
                what = None
            return what

        def moves_on(tile):
            try:
                return mover_at(self.bridge, self.profile, *tile)       # WP7.76: one who walks about
            except Exception:          # a made-up bridge (tests)
                return None

        if len(why.blockers) < 2:
            if why.reason == "people" and why.near is None:
                return self._why_together(why, terrain, start, elevation, target, what_on, moves_on)
            if why.reason != "people" or why.near is None or why.on_target:
                return why
            # WP7.67: one alone is named too, with what checking it showed ("No way to (19,25) was found from here:
            # what stands at (19,24) is in the way" had been said 24 times of a small tree, QWEN T9871)
            what = what_on(why.near)
            if what is None:
                return why
            return _replace(why, words=(_one_blocker(what, why.near, self.memory, terrain, moves_on(why.near),
                                                     _push_clause(pushes.get(why.near), start)),))
        from harness.gen3.clue_watch import BLOCKER_THINGS
        found = []
        for i, tile in enumerate(why.blockers):
            what = what_on(tile)
            clears = (what is not None and what[0] in BLOCKER_THINGS) or (what is None and tile in fixed)
            found.append((not clears, i, tile, what))
        found.sort(key=lambda f: f[:2])
        found = found[:pathfind.MAX_BLOCKERS]
        return _replace(why, near=found[0][2], blockers=tuple(f[2] for f in found),
                                   words=tuple(on_tile_words(f[3], f[2], moves_on(f[2]))
                                               + (f" ({c})" if (c := _push_clause(pushes.get(f[2]), start)) else "")
                                               for f in found))

    def _why_together(self, why: "pathfind.NoWay", terrain: "pathfind.Terrain", start: tuple[int, int], elevation: int,
                      target: tuple[int, int], what_on, moves_on) -> "pathfind.NoWay":
        """``why`` (``people``, nobody alone) with the few whose absence together opens the way named
        (``pathfind.blocking_set``, WP7.80), each boulder with its push as ``_push_clause`` says it (the others of
        the set gone), or with that no run of pushes clears it."""
        found = pathfind.blocking_set(terrain, start, elevation, target)
        if not found:
            return why
        standing = tuple(b for b in terrain.bodies + pathfind.fixed_bodies(terrain) if b not in found)
        words, stuck = [], []
        for b in found[:MAX_TOGETHER]:
            tile = b.current
            text = on_tile_words(what_on(tile), tile, moves_on(tile))
            if b.gfx == pathfind.BOULDER_GFX:
                push = pathfind.push_clears(terrain, start, elevation, b, standing, target)
                clause = _push_clause(push, start) if push is not None and self._strength_now() else None
                text += f" ({clause})" if clause else ""
                if push is None:
                    stuck.append(f"({tile[0]},{tile[1]})")
            words.append(text)
        if len(found) > len(words):
            words.append(f"and {len(found) - len(words)} more")
        if stuck:          # as ``boulder_words`` says it of one that closes a way alone
            words.append(f"for the boulder{'s' if len(stuck) > 1 else ''} at {' or '.join(stuck)} no run of up to "
                         f"{pathfind.PUSH_DEPTH} pushes was found that does it")
        return _replace(why, together=tuple(b.current for b in found), words=tuple(words))

    def _strength_now(self) -> bool:
        """Strength is in use on this map now (``tilemap.strength_on``, the game's flag)."""
        try:
            return strength_on(self.bridge, self.profile)
        except Exception:          # a made-up bridge (tests)
            return False

    def _no_way_notes(self, walk: WalkRun, key: str, here: tuple[int, int]) -> None:
        """What the memory adds to a walk_to that found no way from the start (see "Why no way was
        found"): the target's part of this place, and the one other place that holds something named at
        those coordinates when this place holds nothing there and the tile cannot be stood on; else the place
        just left, when those coordinates are a way there that leads here (WP7.82)."""
        memory = self.memory
        if memory is None or type(walk) is not WalkRun:
            return
        mat = memory.exit_at(key, here)
        if walk.why is not None and mat is not None and mat.kind in ("mat", "stairs") \
                and mat.direction and walk.target == _ahead(here, mat.direction):
            # WP7.82: the tile past the mat underfoot ("no tile next to it can be reached from here", Mistral T56)
            walk.why = _replace(walk.why, reason="past_mat", words=(
                f"it is past the {'exit mat' if mat.kind == 'mat' else 'stairs'} you stand on: press "
                f"{mat.direction.upper()} to go out",))
            return
        if not (walk.why is not None and any("Strength is in use" in w for w in walk.why.words)):
            # item 133: a push named just before opens the way, so "no way you have used reaches the south part now" of the
            # floor the player stands on, with the boulder between, read as another way in being needed (T56949)
            walk.part = _parts.other_part_words(memory, key, walk.target, here)
        if walk.why is not None and walk.why.reason == "not_standable" and not walk.why.arrow \
                and not memory.holds_named(key, walk.target):
            found = memory.elsewhere_list(key, walk.target, limit=2)
            if len(found) == 1:
                walk.elsewhere = found[0][0].upper() + found[0][1:] + "."
        if walk.elsewhere is None:
            walk.elsewhere = memory.led_here(key, walk.target)

    def _pad_lead(self, facts: Facts, tile) -> tuple[int, int] | None:
        """Where the warp pad at ``tile`` of the map ``facts`` are on puts the player, when its destination is this
        same map (``parts.same_map_warps``, WP7.64); else None."""
        s = facts.snapshot
        try:
            pads = _parts.same_map_warps(self.bridge, self.profile, f"{s.map_group}.{s.map_num}")
        except Exception:          # a made-up bridge with no ROM (tests)
            return None
        return pads.get(tuple(tile))

    def _surf_plan(self, walk: WalkRun, terrain: "pathfind.Terrain", start: tuple[int, int], level: int,
                   facts: Facts) -> "pathfind.Route | None":
        """When no plan was found: the walk to the shore where Surf would take the way on (``pathfind.surf_route``),
        if the party can Surf (``surf_usable``); else None (WP7.64). Not for a way around a blocked run."""
        if type(walk) not in (WalkRun, GoRun) or not surf_usable(facts):
            return None
        if self._only_movers_close(terrain, start, level, [walk.aim], walk.stops):      # item 135
            return None
        route = pathfind.surf_route(terrain, start, level, walk.aim, walk.stops)
        if route is not None:
            walk.surf = route.target
        return route

    def _unexplained_block(self, step: "pathfind.Step", facts: Facts, terrain: "pathfind.Terrain") -> bool:
        """A walk's ``move`` step that left the player where they were although the press was taken (they face
        its way now, or the press's trail touched its tile and came back) and nobody stands there to explain it
        (``step_blocked_by_body`` with the bodies read now): the planner took the tile for open when it is not
        (WP7.69). Reads only."""
        s = facts.snapshot
        if (s.x, s.y) == step.to:
            return False
        if s.facing != step.direction and step.to not in (self._last_trail or ()):
            return False                 # the press only turned the player, or was not read: try again
        bodies, elevation = pathfind.read_bodies(self.bridge, self.profile)
        saved, terrain.bodies = terrain.bodies, bodies
        try:
            return not terrain.step_blocked_by_body(*step.to, elevation)
        finally:
            terrain.bodies = saved

    @staticmethod
    def _take(walk: WalkRun, route: "pathfind.Route") -> None:
        walk.kind, walk.stand, walk.face = route.kind, route.stand, route.face
        walk.paths.append("".join(step.direction[0].upper() for step in route.steps))
        walk.planned = walk.steps + _steps_in(route.steps)

    def _walk(self, walk: WalkRun, index: int, before: Facts, cleared: bool, log: TextLog,
              settles: list[Settle], records: list[PressRecord]) -> tuple[Facts, bool, str | None]:
        """Walk to ``walk.target`` (see "Walking" in the module docstring). Returns the last
        facts, whether they were readable, and the event that ends the sequence (None when
        the walk got there and the next item may run)."""
        s = before.snapshot
        walk.start = walk.end = (s.x, s.y)
        walk.facing = s.facing
        walk.place = before.location
        target = walk.target
        if not cleared or before.mode_state.mode != OVERWORLD:
            walk.ended, walk.reason = "not_free", _busy_reason(before.mode_state, cleared)
            return before, cleared, WALK_FAILED
        terrain = self._terrain()
        if pathfind.target_kind(terrain, target, terrain.player_elevation) == "off_map":
            walk.ended = "off_map"
            walk.size = (terrain.width, terrain.height)
            memory = self.memory
            if memory is not None:
                walk.elsewhere = memory.where_else(f"{s.map_group}.{s.map_num}", target)
            return before, cleared, WALK_FAILED
        if terrain.seen is not None and target not in terrain.seen:
            walk.ended = "dark"         # not seen in the dark: no walk there, and nothing said of what it is (WP7.62)
            return before, cleared, WALK_FAILED
        self._avoid(walk, terrain, s)
        # WP7.80 (item 83): an exit that only Surf reaches can have water for its own tile (Pallet Town's south edge
        # x=7..10): the plan to it is "stand beside it", at its shore, and the edge was then pressed into from there
        by_surf = isinstance(walk, GoRun) and walk.by_surf
        route = None if by_surf else self._plan(walk, terrain, (s.x, s.y), terrain.player_elevation, s)
        if route is None and not by_surf and self._await_movers(walk, terrain, (s.x, s.y), [walk.aim], log, settles):
            route = self._plan(walk, terrain, (s.x, s.y), terrain.player_elevation, s)
        if walk.waited:
            before, cleared = self.facts()
            if before.mode_state.mode != OVERWORLD or not before.mode_state.idle:
                walk.ended, walk.reason = "not_free", _busy_reason(before.mode_state, cleared)
                return before, cleared, WALK_FAILED
        if route is None:
            route = self._surf_plan(walk, terrain, (s.x, s.y), terrain.player_elevation, before)
        if route is not None and route.kind == "warp":
            level = terrain.elevation(*target)
            cls = terrain.tile(target[0], target[1], level if level not in (0, 15) else terrain.player_elevation)[0]
            walk.warp = _WARP_WORDS.get(cls)
            grid = getattr(terrain, "grid", None)
            if cls == PRESS_WARP and grid is not None and grid.classify(target[0], target[1], terrain.player_elevation)[2]:
                walk.warp = "stairs"        # side stairs (the bedroom's), not an exit mat
            elif cls == STEP_WARP and grid is not None and grid.behavior(*target) == grid.mb.fall_warp:
                walk.warp = "hole"          # WP7.74: one way down, not "the entrance"
        if route is None:
            walk.ended = "no_way"
            walk.why = self._why(terrain, (s.x, s.y), terrain.player_elevation, target, before)
            walk.solid = pathfind.solid(terrain, target, terrain.player_elevation)
            if walk.why.reason == "closed_off" and type(walk) is WalkRun and surf_usable(before):      # WP7.80
                walk.why = self._surf_why(walk, terrain, (s.x, s.y), terrain.player_elevation) or walk.why
            self._no_way_notes(walk, f"{s.map_group}.{s.map_num}", (s.x, s.y))
            return before, cleared, WALK_FAILED
        self._take(walk, route)
        queue = list(route.steps)
        # A walk to someone (WP2.17): if they move off the tile, the walk follows them.
        person = next((b.slot for b in terrain.bodies if b.current == target), -1) \
            if type(walk) is WalkRun and route.face is not None else -1
        if person >= 0:
            walk.moves = self._moves_of(person)          # WP7.76

        def replan() -> bool:
            """Plan again from here with the people where they stand now. False: give up."""
            nonlocal route, queue, before, cleared
            if self._let_go(log, settles):         # a plan starts where the bike stops (WP7.63)
                before, cleared = self.facts()
                walk.end = (before.snapshot.x, before.snapshot.y)
            walk.replans += 1
            if walk.replans > pathfind.MAX_REPLANS:
                walk.ended, walk.event = "blocked", BLOCKED
                return False
            terrain.bodies, elevation = pathfind.read_bodies(self.bridge, self.profile)
            terrain.soft = pathfind.read_unloaded(self.bridge, self.profile)
            them = pathfind.body_of(terrain.bodies, person)
            if them is not None and them.current != walk.aim:
                walk.moved = them.current      # the one walked to has moved: plan to stand beside them
            here = (before.snapshot.x, before.snapshot.y)
            again = None if by_surf else self._plan(walk, terrain, here, elevation, before.snapshot)
            if again is None and not by_surf and self._await_movers(walk, terrain, here, [walk.aim], log, settles):
                before, cleared = self.facts()
                again = self._plan(walk, terrain, here, elevation, before.snapshot)
            if again is not None:
                walk.surf = None
            else:
                again = self._surf_plan(walk, terrain, here, elevation, before)
            if again is None:
                walk.ended = "no_way"
                # WP2.17: said as for a walk that found none from the start ("what stands at (15,69)
                # is in the way": a Cut tree on Route 2, H T228 to T239)
                walk.why = self._why(terrain, here, elevation, walk.aim, before)
                if isinstance(walk, DetourRun):        # WP7.80: who closes the way round now (Terra T22613)
                    walk.mover = self._mover_in_way(terrain, here, elevation, walk.target, walk.jumps)
                if walk.why.reason in ("not_standable", "closed_off") and surf_usable(before):
                    # WP7.76: a walk by Surf whose way to the shore someone closes now (Terra T16154: "that tile
                    # cannot be stood on, and no tile next to it can be reached from here", of the water it went to)
                    walk.why = self._surf_why(walk, terrain, here, elevation) or walk.why
                return False
            route, queue = again, list(again.steps)
            self._take(walk, again)
            return True

        while True:
            if not queue:
                if route.face is None or walk.surf is not None:
                    break
                # About to turn toward the target: if whoever stood there has walked off, the
                # tile is now one to stand on, and the turn would step onto it. Plan again: beside
                # where they went when the target was someone (WP2.17), else onto the tile.
                terrain.bodies, elevation = pathfind.read_bodies(self.bridge, self.profile)
                goal = walk.aim
                if pathfind.target_kind(terrain, goal, elevation) == "beside":
                    break
                if person >= 0:
                    # The one walked to has moved (a person in mid-step still holds the tile they
                    # left, so a plan onto it finds no way: L T21, T79, T106). Follow them; when
                    # that cannot be done, the walk still got where it was planned to.
                    them = pathfind.body_of(terrain.bodies, person)
                    if them is None:
                        walk.ended, walk.gone = "gone", True
                        return before, cleared, WALK_FAILED
                    was = walk.moved
                    walk.moved = them.current
                    if walk.replans < pathfind.MAX_REPLANS and replan():
                        continue
                    walk.moved, walk.lost = was, them.current     # beside where they were, not where they are
                    walk.ended, walk.event = "arrived", None
                    walk.planned = walk.steps
                    return before, cleared, None
                if not replan():
                    return before, cleared, (BLOCKED if walk.ended == "blocked" else WALK_FAILED)
                continue
            if walk.steps >= walk.max_steps:
                walk.ended = "cap"
                walk.planned = walk.steps + _steps_in(queue)
                if self._let_go(log, settles):
                    before, cleared = self.facts()
                    walk.end = (before.snapshot.x, before.snapshot.y)
                return before, cleared, WALK_FAILED
            step = queue[0]
            terrain.bodies, elevation = pathfind.read_bodies(self.bridge, self.profile)
            if step.kind != "warp" or step.to != (before.snapshot.x, before.snapshot.y):
                # someone walked into the way (of a slide: onto any tile it goes over, WP7.60)
                if any(terrain.blocked_by_body(*t, elevation) for t in step.via) if step.via \
                        else terrain.step_blocked_by_body(*step.to, elevation):
                    walk.blocked_note = self._blocked_note(_BUTTON_OF[step.direction], before)
                    if not replan():
                        return before, cleared, (BLOCKED if walk.ended == "blocked" else WALK_FAILED)
                    continue
            here = (before.snapshot.x, before.snapshot.y)
            self._keep_next = step.kind == "hold"         # a ride on a slope keeps the pad held (WP7.63)
            before, cleared, event = self._walk_step(walk, index, _BUTTON_OF[step.direction], before, log,
                                                     settles, records)
            pos = walk.end
            moved = pos != here or event == MAP_CHANGED
            if step.kind == "warp" and event != MAP_CHANGED and pos not in (here, step.to) \
                    and self._pad_lead(before, step.to) == pos:
                # WP7.64: a warp pad whose destination is this same map (Silph Co., the Saffron City Gym) moves the
                # player with no change of map. Before, the walk planned again from where it put the player, stepped
                # onto the pad again and went round to the 64-step cap (terra T3662, T3986 to T4069).
                walk.pads.append((step.to, pos))
                queue.pop(0)
                walk.planned = walk.steps + _steps_in(queue)
                if event in (MODE_CHANGED, DIALOG_CHANGED):
                    walk.ended, walk.event = "stopped", event
                    return before, cleared, event
                if not queue:
                    walk.ended, walk.event = "arrived", None
                    walk.planned = walk.steps
                    return before, cleared, None
                if not replan():
                    return before, cleared, (BLOCKED if walk.ended == "blocked" else WALK_FAILED)
                continue
            if step.kind in ("hold", "ride"):
                walk.rides += 1
            if self._kept is not None and pos != step.to:
                # a held step that did not go as planned: let go first, so that the plan starts from where the
                # bike stops (WP7.63)
                self._let_go(log, settles)
                before, cleared = self.facts()
                pos = walk.end = (before.snapshot.x, before.snapshot.y)
            if moved and not (step.kind == "warp" and event == MAP_CHANGED):
                walk.steps += 1          # the press through a door, stairs or mat is not a step ("Walking")
            if step.kind == "jump" and moved and pos == step.to:
                walk.ledges.append(((here[0] + step.to[0]) // 2, (here[1] + step.to[1]) // 2, step.direction))
                walk.ledge_place = before.location
            if walk.records and walk.records[-1].slide is not None:
                walk.slides.append(walk.records[-1].slide)
            if pos == step.to and moved or step.kind == "warp" and event == MAP_CHANGED:
                queue.pop(0)
            walk.planned = walk.steps + _steps_in(queue)
            if event in (MAP_CHANGED, MODE_CHANGED, DIALOG_CHANGED):
                arrived = not queue and (route.kind in ("arrive", "warp")) and (route.kind == "warp") == (event == MAP_CHANGED)
                walk.ended, walk.event = ("arrived" if arrived else "stopped"), event
                return before, cleared, event
            if moved and pos == step.to:
                if step.kind != "warp" and queue:
                    _, elevation = pathfind.read_bodies(self.bridge, self.profile)
                    if elevation != step.elevation and not replan():     # the level is not what was planned
                        return before, cleared, (BLOCKED if walk.ended == "blocked" else WALK_FAILED)
                continue
            if not moved and step.kind == "move" and self._unexplained_block(step, before, terrain):
                walk.closed.append(step.to)      # the planner took it for open: never planned through again (WP7.69)
            if not replan():         # blocked by someone who moved, or ended somewhere else
                return before, cleared, (BLOCKED if walk.ended == "blocked" else WALK_FAILED)

        if route.face is not None and before.snapshot.facing != route.face:
            here = (before.snapshot.x, before.snapshot.y)
            dx, dy = DIRECTIONS[_BUTTON_OF[route.face]]
            if self._boulder_at((here[0] + dx, here[1] + dy)):
                # With Strength in use a full press toward a boulder pushes it, and the result said nothing of it
                # (Luna T51957: "Walked 4 steps to (7,19), next to (7,18), facing up, then nothing changed", and the
                # boulder stood at (7,17)); a short one only turns the player (item 108).
                flags = self.bridge.read8(self.profile.symbol("gPlayerAvatar") + AVATAR_FLAGS)
                self._hold_for = None if flags & (AVATAR_FLAG_BIKE | AVATAR_FLAG_SURFING) else TURN_HOLD_FRAMES["foot"]
            before, cleared, event = self._walk_step(walk, index, _BUTTON_OF[route.face], before, log,
                                                     settles, records)
            if event in (MAP_CHANGED, MODE_CHANGED, DIALOG_CHANGED):
                walk.ended = "arrived" if walk.end == here else "stopped"
                walk.event = event
                return before, cleared, event
            if walk.end != here:     # the tile toward the target was free after all, and the player stepped
                walk.ended = "moved_off"
                return before, cleared, WALK_FAILED
        walk.ended = "arrived"
        walk.planned = walk.steps
        if walk.surf is not None:
            walk.ended = "surf"          # at the shore, facing the water the way goes on over (WP7.64)
            return before, cleared, WALK_FAILED
        if route.kind == "beside" and type(walk) is WalkRun:
            # The target cannot be stood on: say what it is, in the words of a blocked move's note
            # (see "Notes on the map"). Read on the settled frame the walk ended on.
            toward = _toward(walk.end, walk.aim) or before.snapshot.facing
            walk.target_note = blocked_note(self.bridge, self.profile, toward, before.mode_state, target=True,
                                            names=self._names())
            if walk.target_note and toward == "up" and walk.target_note.startswith("A waterfall ") \
                    and waterfall_usable(before):
                walk.target_note += f" {WATERFALL_HINT}."
            again = self._regrown(before, tuple(walk.aim))
            if walk.target_note and again:
                walk.target_note += " " + again
        if not walk.steps and route.kind == "arrive" and type(walk) is WalkRun:
            walk.underfoot = underfoot_words(self.bridge, self.profile, before.mode_state)
        return before, cleared, None

    def _explore(self, ex: ExploreRun, index: int, before: Facts, cleared: bool, log: TextLog,
                 settles: list[Settle], records: list[PressRecord], offered: bool) -> tuple[Facts, bool, str | None]:
        """Walk to the exploration target (see "Exploring" in the module docstring). Returns the last
        facts, whether they were readable, and the event that ends the sequence (None when the walk got
        to a tile to stand on and the next item may run)."""
        s = before.snapshot
        ex.start = ex.end = (s.x, s.y)
        ex.facing = s.facing
        ex.place = before.location
        if not offered:
            ex.ended = "unavailable"
            return before, cleared, EXPLORE_UNAVAILABLE
        if not cleared or before.mode_state.mode != OVERWORLD:
            ex.ended, ex.reason = "not_free", _busy_reason(before.mode_state, cleared)
            return before, cleared, WALK_FAILED
        target = self.explore_target(before) if self.explore_target is not None else None
        if target is None:
            ex.ended = "no_target"
            return before, cleared, WALK_FAILED
        ex.target, ex.target_text, ex.target_kind, ex.press = tuple(target.tile), target.text, target.kind, target.press
        before, cleared, event = self._walk(ex, index, before, cleared, log, settles, records)
        if event is None and ex.press is not None:
            # On the tile an exit is used from: one press through it (an edge is crossed, a door, stairs or
            # mat is gone through), as a go_to does over an edge.
            ex.walk_words = _plain_walk_phrase(ex) if ex.steps else None
            ex.through = True
            spot = ex.end
            size = pathfind.map_dimensions(self.bridge, self.profile)
            dx, dy = DIRECTIONS[_BUTTON_OF[ex.press]]
            ex.edge = size is not None and not (0 <= spot[0] + dx < size[0] and 0 <= spot[1] + dy < size[1])
            ex.planned = ex.steps + (1 if ex.edge else 0)
            before, cleared, event = self._walk_step(ex, index, _BUTTON_OF[ex.press], before, log, settles, records)
            if ex.edge and (event == MAP_CHANGED or ex.end != spot):
                ex.steps += 1        # a step over the edge counts; the press through a door does not ("Walking")
            if event in (MAP_CHANGED, MODE_CHANGED, DIALOG_CHANGED):
                ex.ended, ex.event = ("arrived" if event == MAP_CHANGED else "stopped"), event
            elif event == BLOCKED:
                ex.ended, ex.event = "blocked", BLOCKED
            else:
                ex.ended, event = "moved_off", WALK_FAILED
        if event == MAP_CHANGED:
            ex.entered = getattr(before, "place", before.location)
        return before, cleared, event

    def _claim_test(self, ct: ClaimTestRun, index: int, before: Facts, cleared: bool, log: TextLog,
                    settles: list[Settle], records: list[PressRecord], walks: list[WalkRun],
                    spec: dict[str, Any] | None) -> tuple[Facts, bool, str | None]:
        """Walk toward the open offer's target (see "Testing a claim" in the module docstring): through the
        used exits ``claim_test_step`` names, one leg each, then to the final tile. Returns the last facts,
        whether they were readable and the event that ends the sequence (None only when it got there)."""
        s = before.snapshot
        ct.start, ct.place = (s.x, s.y), before.location
        if not spec:
            ct.ended = "unavailable"
            return before, cleared, TEST_UNAVAILABLE
        ct.spec = dict(spec)
        if not cleared or before.mode_state.mode != OVERWORLD:
            ct.ended, ct.reason = "not_free", _busy_reason(before.mode_state, cleared)
            return before, cleared, WALK_FAILED
        memory = self.memory
        key = spec.get("key")

        def seen() -> int:
            m = memory.maps.get(key) if memory is not None else None
            return len(m.seen) if m is not None else 0

        ct.seen_before = seen()
        event: str | None = None
        while True:
            if not cleared or before.mode_state.mode != OVERWORLD:
                # an exit gone through led into a scene, a message or a battle: the test stops there
                ct.ended, ct.event = "stopped", event or MODE_CHANGED
                event = ct.event
                break
            what, data = self.claim_test_step(before, spec) if self.claim_test_step is not None else ("no_way", None)
            if what == "seen":
                ct.ended = "seen"
                event = None
                break
            if what == "no_way" or (what == "hop" and len([g for g in ct.legs if g.entered]) >= MAX_TEST_EXITS):
                ct.ended = "no_way" if what == "no_way" else "exits"
                event = WALK_FAILED
                break
            leg = _TestLeg(len(walks), ct.run, None, max_steps=TEST_LEG_STEPS)
            walks.append(leg)
            ct.legs.append(leg)
            if what == "final":
                leg.target = tuple(data)
                leg.approach = spec.get("kind") == "exit"
                before, cleared, event = self._walk(leg, index, before, cleared, log, settles, records)
                ct.ended = "arrived" if event is None else leg.ended
                break
            snap = before.snapshot
            terrain = self._terrain()
            self._avoid(leg, terrain, snap)
            best = choose_exit(terrain, (snap.x, snap.y), terrain.player_elevation, list(data), leg.stops)
            if best is None:
                ct.legs.pop()
                walks.pop()
                ct.ended, event = "no_way", WALK_FAILED
                break
            _, _, link, tile = best
            leg.target, leg.exit_label = tile, link.label
            before, cleared, event = self._walk(leg, index, before, cleared, log, settles, records)
            if event is None and is_edge(link):
                leg.planned = leg.steps + 1
                spot = leg.end
                before, cleared, event = self._walk_step(leg, index, _BUTTON_OF[link.direction], before, log,
                                                         settles, records)
                if event == MAP_CHANGED or leg.end != spot:
                    leg.steps += 1
                if event in (MODE_CHANGED, DIALOG_CHANGED):
                    leg.ended, leg.event = "stopped", event
                elif event == BLOCKED:
                    leg.ended, leg.event = "blocked", BLOCKED
                elif event != MAP_CHANGED:
                    leg.ended, event = "moved_off", WALK_FAILED
            if event == MAP_CHANGED or (event is None and leg.pads):
                # (a warp pad of this map, WP7.64: into another part of the same place, an exit as any other)
                leg.ended = "arrived"
                leg.entered = getattr(before, "place", before.location)
                continue
            if event is None:          # a warp walk that ended without the map changing (should not happen)
                leg.ended, event = "moved_off", WALK_FAILED
            ct.ended = leg.ended
            break
        if ct.ended == "stopped" or (ct.legs and ct.legs[-1].ended == "stopped"):
            ct.ended = "stopped"
            last = ct.legs[-1].records[-1] if ct.legs and ct.legs[-1].records else None
            ct.battle = before.mode == BATTLE or (last is not None and (
                last.after.mode == BATTLE or PASSED_TRAINER in last.passed
                or last.after.mode_state.detail == "trainer_approach"))
        ct.event = event
        ct.seen_after = seen()
        return before, cleared, event

    def _go(self, go: GoRun, index: int, before: Facts, cleared: bool, log: TextLog,
            settles: list[Settle], records: list[PressRecord]) -> tuple[Facts, bool, str | None]:
        """Go toward the place ``go.place`` names, through at most one exit (see "Going to a
        place" in the module docstring). Returns the last facts, whether they were readable and
        the event that ends the sequence (None only when the player is already there)."""
        s = before.snapshot
        go.start = go.end = (s.x, s.y)
        go.facing = s.facing
        if self.places is None:
            go.ended, go.outcome = "refused", "no_places"
            return before, cleared, WALK_FAILED
        if not cleared or before.mode_state.mode != OVERWORLD:
            go.ended, go.reason = "not_free", _busy_reason(before.mode_state, cleared)
            return before, cleared, WALK_FAILED
        here = f"{s.map_group}.{s.map_num}"
        res = self.places.resolve(go.place, here)
        go.outcome, go.goal, go.names = res.outcome, res.goal, list(res.names)
        go.more, go.signs, go.note = res.more, list(res.signs), res.note
        go.route_why = getattr(res, "why", "")    # WP7.76
        if go.route_why:
            shut = next((t for k, t in getattr(self.places, "shut", ()) if k == here), None)
            if shut is not None and self._strength_now():      # WP7.78, item 74: a boulder on the way out itself
                why = pathfind.why_no_way(self._terrain(), go.start, pathfind.read_bodies(self.bridge, self.profile)[1], shut)
                clause = _push_clause(next(((p, d) for t, p, d in why.pushes if t == shut), None), go.start)
                go.route_why += f"; {clause}" if clause else ""
        go.short = self.places.short(here)
        if res.outcome == "here":
            go.ended, go.reached = "arrived", True
            return before, cleared, None
        if res.outcome != "go":
            go.ended = "refused"
            return before, cleared, WALK_FAILED
        # The first exit: of the links with the fewest exits still to go, the one this map lets the
        # player reach in the fewest steps (an edge is walked onto, then crossed with one press).
        terrain = self._terrain()
        self._avoid(go, terrain, s)
        if is_walk(res.options[0][1]):
            # WP7.66: the place is a part of this map a walk over a ledge leads into (no exit): walk onto its
            # nearest ground. Before, "No way on to Route 24 (west part) is known from here" (Luna T6049, T6225).
            best = walk_into(terrain, (s.x, s.y), terrain.player_elevation, [o[1] for o in res.options])
        else:
            best = choose_exit(terrain, (s.x, s.y), terrain.player_elevation, res.options, go.stops)
        if best is None and self._await_movers(go, terrain, (s.x, s.y), [t for _, o in res.options for t in o.tiles], log,
                                               settles):
            best = choose_exit(terrain, (s.x, s.y), terrain.player_elevation, res.options, go.stops)
        if go.waited:
            before, cleared = self.facts()
            if before.mode_state.mode != OVERWORLD or not before.mode_state.idle:
                go.ended, go.reason = "not_free", _busy_reason(before.mode_state, cleared)
                return before, cleared, WALK_FAILED
        if best is None and surf_usable(before) and not self._only_movers_close(
                terrain, (s.x, s.y), terrain.player_elevation, [t for _, o in res.options for t in o.tiles], go.stops):
            # WP7.64: no way on foot (or on the water the player is on) to any first exit, but one with Surf: the
            # walk goes to the shore (``_walk``'s fall-back) and says how to go on (sol T3591, terra T3216)
            for _, option in res.options:
                tile = next((t for t in option.tiles
                             if pathfind.surf_route(terrain, (s.x, s.y), terrain.player_elevation, t, go.stops)), None)
                if tile is not None:
                    best, go.by_surf = (0, 0, option, tile), True
                    break
        if best is None:
            link = res.options[0][1]
            go.link, go.toward, go.ended = link, self.places.node_name(link.dest_node), "no_way"
            if not is_edge(link) and all(terrain.tile(x, y, terrain.elevation(x, y) if terrain.elevation(x, y) not in
                                                       (0, 15) else terrain.player_elevation)[0] == pathfind.BLOCKED
                                         for x, y in link.tiles):
                go.why = pathfind.NoWay("exit_blocked", link.tiles[0])      # WP7.74: a door closed again
            else:
                go.why = self._why(terrain, (s.x, s.y), terrain.player_elevation, link.tiles[0], before)
                if go.why.reason == "closed_off" and surf_usable(before):          # WP7.80: someone closes the way to the shore
                    go.why = self._surf_why(go, terrain, (s.x, s.y), terrain.player_elevation, link.tiles[0]) or go.why
            return before, cleared, WALK_FAILED
        _, _, link, tile = best
        go.link, go.toward, go.target = link, self.places.node_name(link.dest_node), tile
        before, cleared, event = self._walk(go, index, before, cleared, log, settles, records)
        if event is None and link.direction == BROKEN_ICE:
            before, cleared, event = self._break_ice(go, index, before, cleared, log, settles, records)
        if event is None and is_edge(link):
            # On the edge tile: one press across it.
            go.planned = go.steps + 1
            spot = go.end
            before, cleared, event = self._walk_step(go, index, _BUTTON_OF[link.direction], before, log,
                                                     settles, records)
            if event == MAP_CHANGED or go.end != spot:
                go.steps += 1
            if event in (MAP_CHANGED, MODE_CHANGED, DIALOG_CHANGED):
                go.ended, go.event = ("arrived" if event == MAP_CHANGED else "stopped"), event
            elif event == BLOCKED:
                go.ended, go.event = "blocked", BLOCKED
            else:
                go.ended, event = "moved_off", WALK_FAILED
        if event == MAP_CHANGED:
            after = before.snapshot
            now = f"{after.map_group}.{after.map_num}"
            go.entered = getattr(before, "place", before.location)
            go.reached = self.places.arrived(now, res, (after.x, after.y))
            if not go.reached:
                go.next_up = self.places.next_place(now, res.goal_nodes or res.goal_keys)
        elif event is None and is_walk(link):
            after = before.snapshot
            go.reached = self.places.arrived(f"{after.map_group}.{after.map_num}", res, (after.x, after.y))
        elif event is None and go.pads:
            # WP7.64: a warp pad of this map took the player into another part of it (a link of the same map)
            after = before.snapshot
            now = f"{after.map_group}.{after.map_num}"
            go.reached = self.places.arrived(now, res, (after.x, after.y))
            if not go.reached:
                go.next_up = self.places.next_place(now, res.goal_nodes or res.goal_keys)
        elif event is None:      # a warp walk that ended without the map changing (should not happen)
            go.ended, event = "moved_off", WALK_FAILED
        return before, cleared, event

    def _break_ice(self, go: GoRun, index: int, before: Facts, cleared: bool, log: TextLog, settles: list[Settle],
                   records: list[PressRecord]) -> tuple[Facts, bool, str | None]:
        """The player stands on the thin ice a go_to leads through (WP7.78): whole again when the place was entered, it
        cracked under the walk's last step, or they stood on it already. One step off it and one back on breaks it
        (``IcefallCaveIcePerStepCallback``). None as the event when it did not break (said as "ended at")."""
        terrain = self._terrain()
        spot = go.end
        state = (*spot, terrain.player_elevation)
        for to, entered in pathfind.steps_out(terrain, state):
            d = _toward(spot, to[:2])
            if d is None or isinstance(entered, pathfind.SlidePath) or terrain.ice(*to[:2]) is not None \
                    or terrain.step_blocked_by_body(*to[:2], to[2]) \
                    or terrain.tile(*to[:2], to[2])[0] == PRESS_WARP:
                continue
            if not any(back[:2] == spot for back, _ in pathfind.steps_out(terrain, to)):
                continue
            for word in (d, {"up": "down", "down": "up", "left": "right", "right": "left"}[d]):
                at = go.end
                before, cleared, event = self._walk_step(go, index, _BUTTON_OF[word], before, log, settles, records)
                if go.end != at and event != MAP_CHANGED:
                    go.steps += 1
                go.planned = max(go.planned, go.steps)
                if event is not None:
                    go.ended, go.event = ("arrived" if event == MAP_CHANGED else "blocked" if event == BLOCKED
                                          else "stopped"), event
                    return before, cleared, event
            break
        return before, cleared, None

    def _detour(self, d: DetourRun, index: int, before: Facts, cleared: bool, log: TextLog,
                settles: list[Settle], records: list[PressRecord], origin: tuple[int, int],
                origin_map: tuple[int, int], origin_free: bool, directions: list[str],
                walk_around: WalkAround) -> tuple[Facts, bool, str | None]:
        """Walk around what blocked the leading run, to where the whole run would have ended (see
        "Walking around"), or refuse (``d.ended == "refused"``, nothing pressed, ``d.refusal``
        says why). Returns the last facts, whether they were readable and the event (None when
        the way around arrived)."""
        s = before.snapshot
        d.start = d.end = d.blocked_at = (s.x, s.y)
        d.facing = s.facing
        d.cap = walk_around.cap(d.run_presses)

        def refuse(why: str):
            d.ended, d.refusal = "refused", why
            return before, cleared, None

        if d.blocked_press == d.run_presses - 1:
            return refuse("last_press")         # pressing into something at the end is meant
        if not origin_free or not cleared or before.mode_state.mode != OVERWORLD:
            return refuse("not_free")
        if (s.map_group, s.map_num) != origin_map:
            return refuse("other_map")
        if any(r.push is not None for r in records):
            # WP7.61: a press of the run pushed a boulder, so the run did not go where its presses point, and a
            # way around would walk away from the puzzle the model is working on (Astra T2115, Sol T2605)
            return refuse("pushed")
        terrain = self._terrain()
        level = terrain.player_elevation
        dx, dy = DIRECTIONS[Button[directions[d.blocked_press].upper()]]
        if terrain.tile(s.x + dx, s.y + dy, level)[0] == COUNTER:
            return refuse("counter")            # facing a counter is how one talks across it (WP7.36)
        if self._boulder_at((s.x + dx, s.y + dy)):
            # WP7.69: a press into a boulder is a try to push it (with Strength or not), and a way around put the
            # player past it: "walked around it to (12,17)" was taken for the boulder's new place (Luna T22249,
            # T23146). The note says why it did not move.
            return refuse("boulder")
        d.closed.append((s.x + dx, s.y + dy))   # never planned through: the press just failed to enter it (WP7.69)
        if terrain.biking:
            x, y = origin
            on = [terrain.slope(x, y)]
            for word in directions:
                x, y = x + DIRECTIONS[Button[word.upper()]][0], y + DIRECTIONS[Button[word.upper()]][1]
                on.append(terrain.slope(x, y))
            if any(on):
                return refuse("slope")          # on a Cycling Road slope a press is no tile: the ride decides (WP7.63)
        whole = pathfind.straight_run(terrain, origin, level, directions)
        if whole is None:
            d.edge = _edge_to_cross(terrain, origin, (s.x, s.y), level, directions)
            return refuse("leaves_map")
        if whole.spin is not None:
            return refuse("spin")               # the run steps onto a spinning arrow or ice: its slide decides (WP7.60)
        d.target = whole.end
        if whole.end in d.closed:
            return refuse("end_blocked")        # the run would end on the very tile that blocked it (WP7.69)
        if terrain.seen is not None and whole.end not in terrain.seen:
            return refuse("dark")               # the end is not seen in the dark (WP7.62)
        if pathfind.target_kind(terrain, whole.end, level) != "arrive":
            d.end_class = "P" if terrain.body_at(*whole.end) else terrain.tile(whole.end[0], whole.end[1], level)[0]
            if d.end_class == "P":
                d.end_object = object_at(self.bridge, self.profile, *whole.end)
            return refuse("end_not_standable")  # a door, a sign, someone to face, a wall: meant, or not a place
        self._avoid(d, terrain, s)
        d.jumps = whole.jumps
        route = self._plan(d, terrain, (s.x, s.y), level, s)
        if route is not None and len(route.steps) > d.cap and d.avoided != "plain":
            # Keeping off a stop or someone off the screen made the way around too long: the plain
            # way decides, as before WP7.20 (a detour is short, and what it would avoid is a guess).
            d.plain, d.over_stop, d.over_stop_words = True, None, None
            route = self._plan(d, terrain, (s.x, s.y), level, s)
        if route is None:
            d.mover = self._mover_in_way(terrain, (s.x, s.y), level, whole.end, whole.jumps)    # WP7.76
            d.jumps = None
            # said in the refusal: a walk_to would get there, but only over a ledge this run did not jump
            d.over_ledge = d.mover is None and pathfind.plan(terrain, (s.x, s.y), level, whole.end) is not None
            return refuse("no_way")
        d.way = len(route.steps)
        if d.way == 0:
            d.jumps = None
            return refuse("already_there")
        if d.way > d.cap:
            d.jumps = None
            return refuse("cap")
        d.jumps, d.max_steps = whole.jumps, d.cap
        out = self._walk(d, index, before, cleared, log, settles, records)
        if d.ended == "arrived" and d.kind == "beside" and d.stand is not None and d.stand != d.target:
            d.end_object = object_at(self.bridge, self.profile, *d.target)   # who stepped onto it meanwhile
        return out

    # -- choosing from a menu (see "Choosing from a menu") -------------------------------

    def menu_reading(self) -> ModeState:
        """The mode reading now with the menu's entries and cursor (``read_mode(..., menu=True)``).
        Reads only; the frame is the one the last facts were read at."""
        from harness.gen3.mode import forget_move_pp
        return forget_move_pp(self.bridge, self.profile, read_mode(self.bridge, self.profile, menu=True))  # WP7.75

    def _choose_press(self, c: ChooseRun, index: int, button: Button, before: Facts, log: TextLog,
                      settles: list[Settle], records: list[PressRecord]) -> tuple[Facts, bool, str | None]:
        """One press of a choose, settled and judged as any press (the stop policy decides)."""
        boxes = log.boxes
        structure_before = self._sig.structure()
        self._before_press(before.mode_state, button, auto=False)
        self.press(button, log)
        st = self.settle(log)
        settles.append(st)
        after, cleared = self.facts()
        c.unreadable += 0 if cleared else 1
        printed = log.boxes > boxes
        changed = self._sig.structure() != structure_before
        event, row = decide(View.of(before), View.of(after), button, printed=printed, changed=changed)
        record = PressRecord(index, button, c.run, before, after, st, printed, changed, "changed", event, row,
                             choose=c.number, passed=self._take_passed())
        self._mark(record)
        records.append(record)
        c.records.append(record)
        c.event = event
        return after, cleared, event

    def _start_goes_on(self, r: PressRecord, cleared: bool) -> bool:
        """Whether the act goes on to the choose after a START press (WP7.48): pressed free in the field,
        no message printed on the way, and the settled screen is the start menu, idle, with the entries
        the reader lists. Reads only."""
        if not cleared or r.printed or r.button != Button.START or kind(r.before.mode_state) != FIELD:
            return False
        ms = self.menu_reading()
        return ms.detail == "start_menu" and ms.menu is not None and ms.idle and kind(ms) == MENU_KIND

    def _close_goes_on(self, r: PressRecord, cleared: bool) -> bool:
        """Whether the act goes on to the press or walk after a B (WP7.92, item 159): the B was pressed on the start menu
        or on a screen opened from it (``START_SCREENS``), out of battle, printed nothing, the map did not change, and
        the settled screen is the field, free and idle, with no text up. Never after a dialog or a question closed by B.
        Reads only."""
        b = r.before.mode_state
        if not cleared or r.printed or r.button != Button.B or b.mode == BATTLE or b.detail not in START_SCREENS:
            return False
        if (r.before.snapshot.map_group, r.before.snapshot.map_num) != (r.after.snapshot.map_group,
                                                                         r.after.snapshot.map_num):
            return False
        ms = self.menu_reading()
        return kind(ms) == FIELD and ms.idle and ms.text is None and ms.mode == OVERWORLD

    def _start_again_goes_on(self, c: ChooseRun, cleared: bool) -> bool:
        """Whether the act goes on to a B after ``c`` (WP7.92, item 159): its A, on a screen opened from the start menu
        (``START_SCREENS``, out of battle), brought the start menu back, idle and listed, with no message on the way.
        B on the start menu closes it; ``_close_goes_on`` then decides on what follows. Reads only."""
        last = c.records[-1] if c.records else None
        if c.ended != "chosen" or last is None or last.button != Button.A or not cleared or last.printed:
            return False
        if c.detail not in START_SCREENS or c.detail == "start_menu" or last.before.mode_state.mode == BATTLE:
            return False
        ms = self.menu_reading()
        return ms.detail == "start_menu" and ms.menu is not None and ms.idle and kind(ms) == MENU_KIND

    def _free_goes_on(self, c: ChooseRun, cleared: bool) -> bool:
        """Whether the act goes on to a press or walk after ``c`` (WP7.74): its A chose an entry and the settled
        screen is the field, free and idle, with no text up. Reads only."""
        last = c.records[-1] if c.records else None
        if c.ended != "chosen" or last is None or last.button != Button.A or not cleared:
            return False
        if last.stop == MAP_CHANGED or any(
                (r.before.snapshot.map_group, r.before.snapshot.map_num)
                != (r.after.snapshot.map_group, r.after.snapshot.map_num) for r in c.records):
            return False        # a change of map always stops (YES to Dig, a warp after a question)
        ms = self.menu_reading()
        return kind(ms) == FIELD and ms.idle and ms.text is None and ms.mode == "overworld"

    def _reorder_goes_on(self, c: ChooseRun, cleared: bool) -> bool:
        """Whether the act goes on to a button after ``c`` chose where a party member moves (WP7.74): the choose was
        made in the field party menu's reorder mode and the settled screen is the plain party list, idle (Terra
        T12963, T13077, T13163: B and a walk sent after the swap were cut "after the screen changed"). Reads only."""
        last = c.records[-1] if c.records else None
        if c.ended != "chosen" or c.detail != "party_reorder" or last is None or last.button != Button.A or not cleared:
            return False
        ms = self.menu_reading()
        return ms.detail == "party_menu" and ms.idle

    def _chain_goes_on(self, c: ChooseRun, cleared: bool) -> tuple[str | None, str | None]:
        """Whether the act goes on to the next choose after ``c`` pressed its A and the policy said
        stop (see "A chain of chooses"): ``(row, None)`` when it does, the row of the A that opened a
        menu; ``(None, why)`` or ``(None, None)`` when it does not (``why``: ``"yes_no"``, a yes/no
        question is waiting). Reads only."""
        last = c.records[-1] if c.records else None
        if c.ended != "chosen" or last is None or last.button != Button.A or last.stop != DIALOG_CHANGED:
            return None, None
        if not cleared:
            return None, None
        ms = self.menu_reading()
        if _is_yes_no(ms):
            return None, "yes_no"
        if last.row not in CHAIN_ROWS or (last.printed and last.row == 6):
            return None, None
        if ms.menu is None or not ms.idle or kind(ms) not in (MENU_KIND, QUESTION):
            return None, None
        return str(last.row), None

    def _choose(self, c: ChooseRun, index: int, before: Facts, cleared: bool, log: TextLog,
                settles: list[Settle], records: list[PressRecord]) -> tuple[Facts, bool, str | None]:
        """Run one ``Choose``: find the entry, move the cursor there (changing the bag's pocket
        first when the entry is in another one), check that the cursor is on it, press A. Returns
        the last facts, whether they were readable and the stop event (``CHOICE_FAILED`` when no A
        was pressed for a reason of its own)."""
        ms = self.menu_reading() if cleared else before.mode_state
        if not cleared or ms.menu is None or not ms.idle or kind(ms) not in (MENU_KIND, QUESTION):
            c.ended, c.reason = "no_menu", _no_menu_reason(ms, cleared, getattr(self, "naming", False))
            c.detail = ms.detail
            return before, cleared, CHOICE_FAILED
        menu, c.detail = ms.menu, ms.detail
        pocket = pocket_named(menu, c.name)
        if pocket is not None:
            return self._choose_pocket(c, index, pocket, menu, before, cleared, log, settles, records)
        outcome, found = match_choice(menu.choices, c.name)
        if outcome != "found":
            c.ended, c.outcome = "refused", outcome
            c.names = [menu.choices[i].line for i in found] if found else _offered(menu)
            if outcome == "unknown" and c.detail == "battle_action_menu":
                c.first = _first_entry(before, menu, c.name)
            return before, cleared, CHOICE_FAILED
        target = menu.choices[found[0]]
        c.label, c.line = target.label, target.line
        if target.pocket is not None:
            # An item of another pocket: LEFT and RIGHT change the pocket (no wrap), one at a time.
            for _ in range(len(menu.pockets)):
                if menu.pocket == target.pocket:
                    break
                button = Button.RIGHT if target.pocket > menu.pocket else Button.LEFT
                was = menu.pocket
                c.moves.append(button.value)
                before, cleared, event = self._choose_press(c, index, button, before, log, settles, records)
                if event is not None:
                    c.ended = "stopped"
                    return before, cleared, event
                ms = self.menu_reading() if cleared else before.mode_state
                menu = ms.menu
                if menu is None or ms.detail != c.detail or menu.pocket == was:
                    c.ended = "stuck"
                    return before, cleared, CHOICE_FAILED
            if menu.pocket != target.pocket:
                c.ended = "stuck"
                return before, cleared, CHOICE_FAILED
            c.pocket = menu.pocket_name
        tried: set[Button] = set()
        on_map = menu.layout in (MAP, BOX) # the Fly map (WP2.28), the PC's boxes: the cursor may be on no entry's square
        for _ in range(2 * len(menu.choices) + 8 + (MAP_GRID_WIDTH + MAP_GRID_HEIGHT if on_map else 0)):
            at = _entry_index(menu, target)
            if at is None or (menu.cursor is None and not (on_map and menu.spot is not None)):
                c.ended = "stuck"
                return before, cleared, CHOICE_FAILED
            if menu.cursor == at:
                break
            button = _cursor_toward(menu, at, tried)
            if button is None:
                c.ended = "stuck"
                return before, cleared, CHOICE_FAILED
            was = (menu.cursor, menu.spot)
            c.moves.append(button.value)
            before, cleared, event = self._choose_press(c, index, button, before, log, settles, records)
            if event is not None:
                c.ended = "stopped"
                return before, cleared, event
            ms = self.menu_reading() if cleared else before.mode_state
            if ms.menu is None or ms.detail != c.detail or not ms.idle:
                c.ended = "stuck"
                return before, cleared, CHOICE_FAILED
            menu = ms.menu
            if (menu.cursor, menu.spot) == was:
                tried.add(button)       # that way does not move it (an edge without wrap): try the other
            else:
                tried.clear()
        else:
            c.ended = "stuck"
            return before, cleared, CHOICE_FAILED
        # Never A on a guess: the reading right before the press has the cursor on the entry.
        at = _entry_index(menu, target)
        if at is None or menu.cursor != at or menu.choices[at].label != target.label:
            c.ended = "stuck"
            return before, cleared, CHOICE_FAILED
        before, cleared, event = self._choose_press(c, index, Button.A, before, log, settles, records)
        c.ended = "chosen"
        return before, cleared, event

    def _choose_pocket(self, c: ChooseRun, index: int, pocket: int, menu: Menu, before: Facts, cleared: bool,
                       log: TextLog, settles: list[Settle], records: list[PressRecord]
                       ) -> tuple[Facts, bool, str | None]:
        """A choose that names a bag pocket (``pocket_named``): LEFT or RIGHT, one pocket at a time and
        each checked, until the bag shows it; no A. Ends ``pocket`` (also when the bag already showed
        it: nothing pressed), ``stopped`` or ``stuck`` (WP7.41: models sent "POKé BALLS" and "KEY
        ITEMS" 15 times on the Dec 3 bench, each refused as no entry)."""
        c.label = c.line = c.pocket = menu.pockets[pocket]
        for _ in range(len(menu.pockets)):
            if menu.pocket == pocket:
                break
            button = Button.RIGHT if pocket > menu.pocket else Button.LEFT
            was = menu.pocket
            c.moves.append(button.value)
            before, cleared, event = self._choose_press(c, index, button, before, log, settles, records)
            if event is not None:
                c.ended = "stopped"
                return before, cleared, event
            ms = self.menu_reading() if cleared else before.mode_state
            menu = ms.menu
            if menu is None or ms.detail != c.detail or menu.pocket == was:
                c.ended = "stuck"
                return before, cleared, CHOICE_FAILED
        if menu.pocket != pocket:
            c.ended = "stuck"
            return before, cleared, CHOICE_FAILED
        c.ended = "pocket"
        return before, cleared, None

    # --- Typing a name (WP7.40)-----------------------------------------------------------------

    def _type_press(self, t: TypeRun, index: int, button: Button, before: Facts, log: TextLog,
                    settles: list[Settle], records: list[PressRecord]
                    ) -> tuple[Facts, bool, str | None, "gmode.NamingState | None"]:
        """One press of a type, settled and judged as any press; with the naming screen after it (None
        when it is gone or not taking keys)."""
        boxes = log.boxes
        structure_before = self._sig.structure()
        self._before_press(before.mode_state, button, auto=False)
        self.press(button, log)
        st = self.settle(log)
        settles.append(st)
        after, cleared = self.facts()
        t.unreadable += 0 if cleared else 1
        printed = log.boxes > boxes
        changed = self._sig.structure() != structure_before
        event, row = decide(View.of(before), View.of(after), button, printed=printed, changed=changed)
        record = PressRecord(index, button, t.run, before, after, st, printed, changed, "changed", event, row,
                             typing=t.number, passed=self._take_passed())
        self._mark(record)
        records.append(record)
        t.records.append(record)
        t.moves.append(button.value)
        t.event = event
        ns = gmode.naming_state(self.bridge, self.profile) if after.mode_state.detail == "naming_screen" else None
        return after, cleared, event, (ns if ns is not None and ns.ready else None)

    def _type(self, t: TypeRun, index: int, before: Facts, cleared: bool, log: TextLog,
              settles: list[Settle], records: list[PressRecord]) -> tuple[Facts, bool, str | None]:
        """Run one ``TypeName`` (see "Typing a name"): check the text against the screen, delete what was
        typed, type each letter (page, cursor, A, each checked), move to OK with START and press it, then
        read the name the game holds. Returns the last facts, whether they were readable and the stop
        event (``NAME_FAILED`` when no OK was pressed)."""
        ns = gmode.naming_state(self.bridge, self.profile) if cleared else None
        if ns is None or not ns.ready or before.mode_state.detail != "naming_screen":
            t.ended = "no_screen"
            t.reason = ("the game is busy" if not cleared
                        else f"no naming screen is open: {_screen_now(before.mode_state)}"
                        if before.mode_state.detail != "naming_screen" else "the naming screen is not ready yet")
            return before, cleared, NAME_FAILED
        t.title, t.most, t.template = ns.title, ns.max_chars, ns.template
        text = t.text
        missing = sorted({c for c in text if _key_for(ns, c) is None}, key=text.index)
        if missing or len(text) > ns.max_chars:
            t.ended, t.reason = "refused", "letters" if missing else "too_long"
            t.missing, t.allowed = missing, _keyboard_words(ns.keys)
            return before, cleared, NAME_FAILED

        def stuck(why: str):
            t.ended, t.reason = ("stopped" if ns is None else "stuck"), why
            t.name = ns.name if ns is not None else None
            return before, cleared, NAME_FAILED

        t.cleared = ns.name
        for _ in range(ns.max_chars + 1):          # B deletes the last letter (DeleteTextCharacter)
            if not ns.name:
                break
            was = ns.name
            before, cleared, _, ns = self._type_press(t, index, Button.B, before, log, settles, records)
            if ns is None or ns.name != was[:-1]:
                return stuck("B did not delete a letter")
        for ch in text:
            kb, row, col = _key_for(ns, ch)
            for _ in range(len(ns.keys)):          # SELECT swaps to the next keyboard
                if ns.keyboard == kb:
                    break
                was = ns.keyboard
                before, cleared, _, ns = self._type_press(t, index, Button.SELECT, before, log, settles, records)
                if ns is None or ns.keyboard == was:
                    return stuck("SELECT did not change the keyboard")
            if ns.keyboard != kb:
                return stuck("the keyboard with that letter did not come up")
            for _ in range(2 * gmode.NAMING_KEYBOARD_COLUMNS + gmode.NAMING_KEYBOARD_ROWS):
                x, y = ns.cursor
                if (x, y) == (col, row):
                    break
                if x >= ns.columns:                # the button column: LEFT goes back onto the keys
                    button = Button.LEFT
                elif y != row:                     # rows wrap (HandleDpadMovement)
                    rows = gmode.NAMING_KEYBOARD_ROWS
                    button = Button.DOWN if (row - y) % rows <= (y - row) % rows else Button.UP
                else:                              # never across the button column
                    button = Button.RIGHT if col > x else Button.LEFT
                before, cleared, _, ns = self._type_press(t, index, button, before, log, settles, records)
                if ns is None or ns.cursor == (x, y):
                    return stuck(f"{button.value} did not move the cursor")
            if ns.cursor != (col, row):
                return stuck("the cursor did not get to the letter")
            was = ns.name
            before, cleared, _, ns = self._type_press(t, index, Button.A, before, log, settles, records)
            if ns is None or ns.name != was + ch:
                return stuck(f'A did not type "{ch}"')
            t.typed += ch
        if not ns.on_ok:
            before, cleared, _, ns = self._type_press(t, index, Button.START, before, log, settles, records)
            if ns is None or not ns.on_ok:
                return stuck("START did not move the cursor to OK")
        t.name = ns.name
        dest, personality = ns.dest, ns.personality
        before, cleared, event, after_ns = self._type_press(t, index, Button.A, before, log, settles, records)
        if after_ns is not None and after_ns.name == t.name and before.mode_state.detail == "naming_screen":
            ns = after_ns
            return stuck("A on OK did not close the naming screen")
        t.ended = "typed"
        t.result = self._name_held(t.template, dest, personality, before)
        return before, cleared, event

    def _name_held(self, template: int | None, dest: int, personality: int, after: Facts) -> str | None:
        """The name the game holds once a naming screen closed, read from RAM: the player's
        (``SaveBlock2.playerName``), the rival's (``SaveBlock1.rivalName``), a Pokémon's nickname (the
        party member with the screen's personality), else the screen's destination buffer."""
        s = after.snapshot
        if template == gmode.NAMING_PLAYER:
            return s.player_name
        if template == gmode.NAMING_RIVAL:
            return s.rival_name
        for m in after.party:
            if template in gmode.NAMING_MON_TEMPLATES and m.usable and m.personality == personality:
                return m.nickname
        if dest >> 24 in (0x02, 0x03):
            raw = self.bridge.read_range(dest, 11)
            end = raw.find(b"\xff")
            return gmode.gtext.decode(raw[:end + 1] if end >= 0 else raw) or None
        return None


def _is_yes_no(ms: ModeState) -> bool:
    """A yes/no question is on screen: a yes/no box of any kind (``YES_NO_DETAILS``), or any other
    menu whose entries are just YES and NO (a script's multichoice). The entries of a yes/no say
    nothing by themselves (the question does), unlike a menu of named actions (USE, GIVE, TOSS)."""
    if ms.detail in YES_NO_DETAILS:
        return True
    menu = ms.menu
    return menu is not None and len(menu.choices) == 2 and {normal_name(c.label) for c in menu.choices} == {"yes", "no"}


BATTLE_FIRST = (("a move", "fight"), ("an item in your bag", "bag"), ("a Pokémon in your party", "pokemon"))
"""What a name sent at the battle menu can be, and the entry of that menu that leads to it (the app's first game,
item 2: a move such as {"choose": "TACKLE"} sent at the action menu was refused 9 times with only the entries
listed)."""


def _first_entry(before: Facts, menu: Menu, name: str) -> tuple[str, str] | None:
    """For a name the battle's action menu does not list: (what it is, the menu's entry that leads to it, as the
    menu writes it) when it is a move of a Pokémon on the field, an item in the bag, or a party member's name or
    species; None otherwise. Reads the facts only."""
    n = normal_name(name)
    battle = before.battle
    moves = {normal_name(m.name) for b in (battle.player if battle is not None else ()) if not b.absent
             for m in b.moves if m.name}
    items = {normal_name(i.name) for stacks in before.snapshot.bag.values() for i in stacks}
    members = {normal_name(w) for m in before.party for w in (m.nickname, m.species) if w}
    entries = {normal_name(c.label): c.label for c in menu.choices}
    for (what, entry), names in zip(BATTLE_FIRST, (moves, items, members)):
        if n in names and entry in entries:
            return what, entries[entry]
    return None


def _entry_index(menu: Menu, target: Choice) -> int | None:
    """Where ``target`` is among the entries on screen now: the same line, else the same label."""
    shown = menu.shown
    for same in (lambda c: c.line == target.line, lambda c: c.label == target.label):
        found = [i for i, c in enumerate(shown) if same(c)]
        if found:
            return found[0]
    return None


def _cursor_toward(menu: Menu, at: int, tried: set[Button]) -> Button | None:
    """The press that takes the cursor a step toward entry ``at``, leaving out the presses in
    ``tried`` (they did not move it); None when none is left. A COLUMN goes UP or DOWN (the shorter
    way round when the menu wraps), by LEFT or RIGHT while the entry is a whole ``page`` away (WP7.84); a GRID
    goes UP or DOWN to the row, then LEFT or RIGHT."""
    cursor, n = menu.cursor, len(menu.shown)
    if menu.layout == MAP:
        # the Fly map (WP2.28): from the cursor's square to the entry's, rows first, one square a press
        (r0, c0), (r1, c1) = menu.spot or (0, 0), menu.shown[at].at or (0, 0)
        rows = [Button.DOWN if r1 > r0 else Button.UP] if r1 != r0 else []
        cols = [Button.RIGHT if c1 > c0 else Button.LEFT] if c1 != c0 else []
        return next((b for b in rows + cols if b not in tried), None)
    if menu.layout == BOX:             # WP2.30: the PC's box screen
        from harness.gen3.boxes import toward
        step = toward(menu.spot, menu.shown[at].at)
        return Button(step) if step is not None and Button(step) not in tried else None
    if menu.layout == ROW:             # WP2.30: the PC's "which box", LEFT and RIGHT, the shorter way round
        right, left = (at - cursor) % n, (cursor - at) % n
        order = [Button.RIGHT, Button.LEFT] if right <= left else [Button.LEFT, Button.RIGHT]
        return next((b for b in order if b not in tried), None)
    if menu.layout == COLUMN:
        down, up = (at - cursor) % n, (cursor - at) % n
        if not menu.wraps:
            order = [Button.DOWN, Button.UP] if at > cursor else [Button.UP, Button.DOWN]
            if menu.page and abs(at - cursor) >= menu.page:
                order.insert(0, Button.RIGHT if at > cursor else Button.LEFT)
        else:
            order = [Button.DOWN, Button.UP] if down <= up else [Button.UP, Button.DOWN]
    else:
        (r0, c0), (r1, c1) = menu.shown[cursor].at or (0, 0), menu.shown[at].at or (0, 0)
        rows = [Button.DOWN if r1 > r0 else Button.UP] if r1 != r0 else []
        cols = [Button.RIGHT if c1 > c0 else Button.LEFT] if c1 != c0 else []
        order = rows + cols
    return next((b for b in order if b not in tried), None)


def _offered(menu: Menu) -> list[str]:
    """The entries a refused choose names: the menu's own, then the other pockets' items. Their labels, or
    their whole lines when two labels read the same (a party of two Digletts: "DIGLETT Lv15 HP 32/32", WP7.66)."""
    if getattr(menu, "layout", None) == BOX:          # WP2.30: up to 30 Pokémon, which the screen's text lists with their places
        from harness.gen3.boxes import BOX_TITLE, BUTTONS, IN_PARTY, PARTY_SIZE
        return ["the Pokémon listed on the screen"] + [
            c.label for c in menu.choices if c.at[0] in (BOX_TITLE, BUTTONS) or c.at == (IN_PARTY, PARTY_SIZE)]
    if any(c.names is not None for c in menu.choices):     # WP7.84: up to 386 entries
        return ["the Pokémon this list names, by their whole names (----- is one you have not seen)"]
    labels = [normal_name(c.label) for c in menu.choices]
    if len(set(labels)) < len(labels):
        return [c.line for c in menu.choices]
    return [c.label for c in menu.choices]


QUOTE_CHARS = 90
"""A question or text quoted by ``_screen_now`` is cut near this many characters."""


def _screen_now(ms: ModeState) -> str:
    """What is on the screen, in plain words, for a refusal that needed another screen: 'a yes/no question is on the
    screen ("Do you want to give a nickname to this BULBASAUR?"); answer YES first' (the app's first game, item 3: the
    model sent {"type": ...} at the nickname question and read only "no naming screen is open"). "answer YES
    first" only when the question asks for a name, since YES then opens the naming screen."""
    def quote(text: str) -> str:
        text = " ".join(text.split())
        return text if len(text) <= QUOTE_CHARS else text[:QUOTE_CHARS].rsplit(" ", 1)[0] + "..."

    k = kind(ms)
    if _is_yes_no(ms) or k == QUESTION:
        labels = {normal_name(c.label) for c in ms.menu.choices} if ms.menu is not None else {"yes", "no"}
        lines = [ln for ln in (ms.text or "").splitlines() if ln.strip() and not ln.startswith("Send ")
                 and normal_name(ln.strip().lstrip(">").strip()) not in labels]
        asked = quote(" ".join(lines))
        what = "a yes/no question" if _is_yes_no(ms) else "a question"
        words = f"{what} is on the screen" + (f' ("{asked}")' if asked else "")
        if _is_yes_no(ms) and re.search(r"\b(nick)?name\b", asked, re.IGNORECASE):
            words += "; answer YES first"
        return words
    if k == FIELD:
        return "you are free to walk in the field"
    if k == TEXT:
        shown = box_text(ms)
        return "text is on the screen" + (f' ("{quote(shown)}")' if shown else "")
    if ms.detail in _PLACE_WORDS:
        return f"{_PLACE_WORDS[ms.detail]} is on the screen"
    return "another screen is open"


def _no_menu_reason(ms: ModeState, cleared: bool, naming: bool = False) -> str:
    """Why nothing on screen can be chosen from, in a few plain words. On the naming screen it says how a
    name is entered: with the ``naming`` switch the type action, else letter by letter (the app's first real
    game, Dec 14, 2026: the model sent {"choose": "K"} and then pressed its way through 10 turns of letters)."""
    if not cleared:
        return "the game is busy"
    if ms.detail == "naming_screen":
        if naming:
            return 'this is the naming screen: letters are typed, not chosen: send {"type": "NAME"} with the whole name'
        return "this is the naming screen: letters are typed, not chosen: move the cursor to a letter and press A"
    k = kind(ms)
    if k == FIELD:
        return "no menu is open"
    if k == TEXT:
        return "text is on the screen"
    if k in (MENU_KIND, QUESTION) and not ms.idle:
        return "the menu is not ready yet"
    if ms.detail in ("summary", "trainer_card", "pokedex"):     # pokedex: a species' page (WP7.84)
        return "there is nothing to choose on this screen: B goes back"
    if k in (MENU_KIND, QUESTION):
        return "this screen's entries cannot be chosen by name"
    return "no menu the harness can read is open"


def _sign_read_before(r: PressRecord, reads: dict[tuple[int, int], int]) -> bool:
    """Press ``r`` walked into a sign without moving, and the memory had counted a reading of that
    sign (or of the other half of a sign two tiles wide) before the act (``reads``; WP7.22)."""
    if r.sign is None:
        return False
    sb, sa = r.before.snapshot, r.after.snapshot
    if (sb.x, sb.y) != (sa.x, sa.y):
        return False
    x, y = r.sign
    return any(reads.get(t, 0) >= 1 for t in ((x, y), (x - 1, y), (x + 1, y)))


def _steps_in(steps) -> int:
    """The steps of a plan the feedback counts: every press but the one through a door, stairs or
    an exit mat (``Step.kind == "warp"``), which is used, not walked (the rule of WP2.13's
    "Moved 2 steps up, then entered X" for UP x3)."""
    return sum(1 for step in steps if step.kind != "warp")


def choose_exit(terrain: "pathfind.Terrain", start: tuple[int, int], level: int,
                options: list[tuple[int, Any]], stops=()) -> tuple[int, int, Any, tuple[int, int]] | None:
    """The exit tile a go_to walks to: of ``options`` (``(exits to go, places.Link)``, fewest
    first), among those with the fewest exits to go that have a tile the player can reach, the
    tile whose way (``pathfind.plan_avoiding``, keeping off ``stops`` and ``terrain.soft`` where it
    can) crosses none of ``stops``, then an edge tile from which the step over the edge is possible the way the
    player arrives there (``Terrain.crosses``, WP7.84), then the one reached in the fewest steps (ties: the first in
    the order given). An edge tile must be one to stand on, any other exit one to go through. Returns
    ``(exits to go, steps, link, tile)``, or None when no tile of any option can be reached (a
    one-way ledge in the way)."""
    best = rank = None
    for hops, link in options:
        if best is not None and hops > best[0]:
            break
        # an edge tile is stood on, or (WP7.63) ridden over at the top of a Cycling Road slope
        want = ("arrive", "warp") if is_edge(link) else ("arrive",) if link.direction == BROKEN_ICE else ("warp",)
        for tile in link.tiles:
            kind = pathfind.target_kind(terrain, tile, level)
            if kind not in want or (kind == "warp" and is_edge(link)
                                    and pathfind.edge_climb(terrain, tile, level) is None):
                continue
            route = pathfind.plan_avoiding(terrain, start, level, tile, stops).route
            if route is None:
                continue
            at = route.steps[-1].elevation if route.steps else level
            shut = is_edge(link) and kind == "arrive" and not terrain.crosses(tile, link.direction, at)
            mine = (pathfind.crossed(route, stops) is not None, shut, len(route.steps))
            if best is None or mine < rank:
                best, rank = (hops, len(route.steps), link, tile), mine
    return best


def walk_into(terrain: "pathfind.Terrain", start: tuple[int, int], level: int,
              links: list[Any]) -> tuple[int, int, Any, tuple[int, int]] | None:
    """``choose_exit`` for ``places.K_WALK`` links (WP7.66): the ground of the part each leads into that the
    player can stand on and reaches in the fewest steps (ties: the top-left), as ``(0, steps, link, tile)``,
    or None when the walk reaches none of it now (someone in the way)."""
    reach = pathfind.Distances(terrain, start, level)
    best = None
    for link in links:
        for tile in link.tiles:
            found = reach.tiles.get(tile)
            if not found or pathfind.target_kind(terrain, tile, level) != "arrive":
                continue
            key = (found[0][0], tile[1], tile[0])
            if best is None or key < best[0]:
                best = (key, link, tile)
    return None if best is None else (0, best[0][0], best[1], best[2])


def _busy_reason(ms: ModeState, cleared: bool) -> str:
    """Why the player cannot walk now, in a few plain words."""
    if not cleared:
        return "the game is busy"
    if ms.mode == BATTLE:
        return "a battle is on"
    k = kind(ms)
    if k == TEXT:
        return "text is on the screen"
    if k == QUESTION:
        return "a question is waiting for an answer"
    if k == MENU_KIND:
        place = _PLACE_WORDS.get(ms.detail)
        if place is None:
            return "a menu is open"
        back = " (B leaves it)" if ms.detail in _B_GOES_BACK else ""
        return f"a menu is open: {place}{back}"
    return "the game is busy"


_B_GOES_BACK = frozenset({"start_menu", "party_menu", "party_submenu", "bag", "bag_submenu", "option_menu",
                          "trainer_card", "summary", "tm_case"})
"""Screens of the field's START menu that B leaves, one screen at a time (item 138): "because a menu is open" named
neither the screen nor the way out, 46 times in two games of Qwen3.5 9B."""


# --- Feedback -----------------------------------------------------------------------------

_OPEN_WORDS = {
    "dialog": "a dialog opened",
    "yes_no": "a yes/no question appeared",
    "multichoice": "a choice menu appeared",
    "start_menu": "the start menu opened",
    "save_dialog": "the save screen opened",
    "party_menu": "the Pokémon list opened",
    "party_submenu": "a Pokémon submenu opened",
    "party_reorder": "the game asks \"Move to where?\"",
    "bag": "the bag opened",
    "bag_submenu": "an item submenu opened",
    "option_menu": "the options menu opened",
    "trainer_card": "the trainer card opened",
    "summary": "a Pokémon summary opened",
    "cutscene": "a scene started",
    "transition": "the screen is changing",
    "battle_action_menu": "the battle menu appeared",
    "battle_move_menu": "the move list opened",
    "battle_move_switch": "move reordering started",
    "battle_target_menu": "a target choice appeared",
    "battle_yes_no": "a yes/no question appeared",
    "battle_level_up": "a level-up box appeared",
    "battle_message": "battle text appeared",
    "battle_party_menu": "the Pokémon list opened",
    "battle_bag": "the bag opened",
    "forget_move": "the screen to choose a move to forget opened",
    "naming_screen": "the naming screen opened",
    "shop_list": "the shop's item list opened",
    "quantity": "a quantity box appeared",
    "pokedex": "a Pokédex page opened",
    "trainer_approach": "a trainer saw you and is walking over to you",
    "evolution": "a Pokémon started evolving",
    "pc_menu": "the PC's menu opened",
    "pc_item_storage": "the item storage menu opened",
    "pc_items": "the list of items stored in the PC opened",
    "pc_item_submenu": "an item submenu opened",
    "pc_storage_menu": "the Pokémon storage menu opened",
    "pc_box": "the Pokémon storage boxes opened",
    "pc_box_menu": "a box of choices opened",
    "pc_which_box": "the game asks which box",
    "town_map": "the town map opened",
    "fly_map": "the Fly map opened",
    "tm_case": "the TM Case opened",
    "tm_case_submenu": "the TM's USE / GIVE / EXIT box opened",
    "item_scene": "the item scene started",
    "easy_chat": "the screen for choosing words opened",       # WP2.24: the profile's Easy Chat screen
    "easy_chat_yes_no": "a question appeared on the screen for choosing words",
    "pp_move_menu": "the list of its moves opened",       # WP2.27: an Ether's or PP Up's move chooser
    "level_up": "a level-up box appeared",                # WP2.29
    "berry_pouch": "the Berry Pouch opened",
    "berry_pouch_submenu": "the berry's box opened",
    "trade": "the trade started",
    "egg_hatch": "an egg started hatching",               # WP2.30
}
_PLACE_WORDS = {
    "start_menu": "the start menu", "party_menu": "the Pokémon list", "party_submenu": "the Pokémon submenu",
    "party_reorder": "the Pokémon list",
    "bag": "the bag", "bag_submenu": "the item submenu", "option_menu": "the options menu",
    "trainer_card": "the trainer card", "summary": "the summary", "battle_action_menu": "the battle menu",
    "battle_move_menu": "the move list", "battle_move_switch": "the move list", "battle_party_menu": "the Pokémon list",
    "battle_target_menu": "the target choice",
    "battle_bag": "the bag", "shop_list": "the shop's item list", "naming_screen": "the naming screen",
    "pc_menu": "the PC's menu", "pc_item_storage": "the item storage menu",
    "pc_items": "the list of items stored in the PC",
    "pc_storage_menu": "the Pokémon storage menu", "pc_box": "the box screen", "pc_box_menu": "the box of choices",
    "pc_which_box": "the choice of a box", "town_map": "the town map", "tm_case": "the TM Case",
    "berry_pouch": "the Berry Pouch",
    "fly_map": "the Fly map",
    "easy_chat": "the screen for choosing words", "pp_move_menu": "the list of moves",
    "main_menu": "the game's main menu",
}
_OUTCOME_WORDS = {
    "won": "the battle ended: you won", "lost": "the battle ended: you lost",
    "drew": "the battle ended in a draw", "ran": "you got away from the battle",
    "caught": "the battle ended: the Pokémon was caught", "mon fled": "the battle ended: the wild {foe} fled",
    "teleported": "the battle ended: you teleported away",
    "mon teleported": "the battle ended: the wild {foe} teleported away",
    "blown away": "the battle ended: the wild {foe} blew {mine} out of the battle",
    "mon blown away": "the battle ended: {mine} blew the wild {foe} away",
    "forfeited": "the battle ended: you forfeited",
}
"""WP2.23: outcome 5 is told by whose move ended the battle (``reader.OUTCOME_5``); until then every
Teleport and wild Roar or Whirlwind read "you teleported away". ``{foe}`` and ``{mine}`` are the
Pokémon on the field before the press, from the battle lines (``_field_names``)."""


def _field_names(before: Facts) -> dict[str, str]:
    """The foe's species and "your <species>" on the field in a single battle, for the outcome words;
    "Pokémon" and "your Pokémon" when the battle lines do not say (or there are several)."""
    battle = before.battle
    foes = [b for b in battle.opponents if not b.absent] if battle is not None else []
    ours = [b for b in battle.player if not b.absent] if battle is not None else []
    return {"foe": foes[0].species if len(foes) == 1 else "Pokémon",
            "mine": f"your {ours[0].species}" if len(ours) == 1 else "your Pokémon"}


@dataclass
class _Seg:
    """A merged run of events for the feedback line."""

    kind: str
    phrase: str = ""
    count: int = 1
    button: Button | None = None
    buttons: list[Button] = field(default_factory=list)
    tiles: int = 0
    ledge: bool = False
    runs: set[int] = field(default_factory=set)
    blocked_at: tuple[int, int] | None = None
    turned: bool = False
    into: str | None = None      # a move whose last step crossed the map's edge into this place
    entered: bool = False        # a move followed by a press of the same button that entered a place
    spent: int = 0               # presses of the same runs that pushed a boulder instead of moving (WP7.61)
    name_op: str | None = None   # the naming screen (WP7.25): "add", "delete" or "replace"
    chars: str = ""              # the letters added or deleted (in the name's order)
    cursor_to: str | None = None # the key the game moved the cursor to by itself (to OK when the name is full)
    tail: str = ""               # ": the name is now ..." (kept only on the last name segment)
    on_text: bool = False        # "nothing": presses other than A and B while a text box waited (WP2.28)


def _passage_words(memory: "Explorer", last: "PressRecord", back_words: str) -> str:
    """The words for the passage the player just went through, for the count sentence of the
    way-back note (WP7.13): before, it named the way back ("this exit mat" just after walking in
    through a door). A door and its mat are one door; side stairs, stairs; an entrance and its mat,
    an entrance. ``back_words`` are ``tilemap.way_back_exit``'s words for the way back; the exit
    left through is the memory's on the old map (the mat or stairs underfoot with the press, or the
    door or entrance ahead)."""
    b = last.before.snapshot
    old = f"{b.map_group}.{b.map_num}"
    left = None
    if last.button in DIRECTIONS:
        direction = last.button.value.lower()
        here = memory.exit_at(old, (b.x, b.y))
        dx, dy = DIRECTIONS[last.button]
        ahead = memory.exit_at(old, (b.x + dx, b.y + dy))
        if here is not None and here.kind in (K_MAT, K_STAIRS) and here.direction == direction:
            left = here.kind
        elif ahead is not None and ahead.kind in (K_DOOR, K_ENTRANCE):
            left = ahead.kind
    if left == K_DOOR or back_words == "this door":
        return "this door"
    if left == K_STAIRS or back_words == "these stairs":
        return "these stairs"
    if left == K_ENTRANCE or back_words in ("this way", STAND_ON_WORDS):
        return "this entrance"
    return "this exit mat" if left == K_MAT or back_words == "this exit mat" else back_words


def _facing_tile(facts: Facts) -> tuple[int, int] | None:
    """The tile the player faces."""
    s = facts.snapshot
    d = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}.get(s.facing)
    return None if d is None else (s.x + d[0], s.y + d[1])


def _toward(here: tuple[int, int] | None, there: tuple[int, int]) -> str | None:
    """The direction from ``here`` to the tile ``there`` next to it, or None when it is not next to it."""
    if here is None:
        return None
    step = (there[0] - here[0], there[1] - here[1])
    return {(0, -1): "up", (0, 1): "down", (-1, 0): "left", (1, 0): "right"}.get(step)


STRENGTH_OFF = "Strength is not in use here, so pressing into it does not move it."
STRENGTH_NOW_ON = ("Strength was not in use then, so that press did not move it; it is in use now, "
                   "so a press toward it pushes it.")

A_ADVICE = ("press a to check it", "press a while facing it", "talk across it")
"""The words of a block's note (``tilemap.blocked_note``) that tell the player to press A at the tile: an object or a
boulder ("face it and press A to check it"), a sign ("Press A while facing it to read it"), a tile that can be looked
at ("Something there can be looked at: press A while facing it."), a counter ("talk across it"). WP7.94."""

_ON_WARP = re.compile(r" You are on (?:stairs|an exit mat): press [A-Z]+ to use it\.$")


def _advises_a(note: str | None) -> bool:
    """``note`` tells the player to press A at the tile it is about (``A_ADVICE``)."""
    return note is not None and any(words in note.lower() for words in A_ADVICE)


def _advice_followed(note: str) -> str | None:
    """What is left of a block's note once its advice was followed, or the tile no longer holds what it named: only
    the sentence on the stairs or exit mat the player stands on, if any (WP7.94, item 168)."""
    m = _ON_WARP.search(note)
    return m.group(0).strip() if m else None


def _did_nothing_in_field(r: PressRecord) -> bool:
    """The press left the player free on the same tile, facing the same way, and nothing opened."""
    b, a = r.before, r.after
    sb, sa = b.snapshot, a.snapshot
    return (kind(b.mode_state) == FIELD and kind(a.mode_state) == FIELD and r.stop is None
            and (sb.map_group, sb.map_num, sb.x, sb.y, sb.facing) == (sa.map_group, sa.map_num, sa.x, sa.y, sa.facing))


def _press_list(buttons: Sequence[Button]) -> str:
    out: list[str] = []
    i = 0
    while i < len(buttons):
        j = i
        while j < len(buttons) and buttons[j] == buttons[i]:
            j += 1
        n = j - i
        out.append(buttons[i].value if n == 1 else f"{buttons[i].value} x{n}")
        i = j
    return ", ".join(out)


def _times(n: int) -> str:
    return {1: "once", 2: "twice"}.get(n, f"{n} times")


def _battle_names(facts: Facts) -> str | None:
    if facts.battle is None:
        return None
    foes = [f"{b.species} Lv {b.level}" for b in facts.battle.opponents if not b.absent]
    if not foes:
        return None
    return ("trainer's " if facts.battle.is_trainer else "wild ") + " and ".join(foes)


def _battle_on(facts: Facts) -> bool:
    """gMain.inBattle was set at this reading (``debug["in_battle"]``): a battle under way, also on screens that do
    not read as one (the evolution scene after it). A change of mode into a battle from such a reading is not a
    battle starting (WP7.93: "Pressed A: a battle started (wild Golbat Lv 55)" on the evolution scene's yes/no)."""
    debug = getattr(facts.mode_state, "debug", None) or {}
    return bool(debug.get("in_battle"))


def _battle_start_words(after: Facts) -> str:
    """"a battle started (wild Pidgey Lv 3)"; for a demonstration, whose battle it is."""
    who = _battle_names(after)
    ms = after.mode_state
    if gmode.is_old_man_battle(ms):
        return "the old man's catching demonstration started: he battles" \
            + (f" a {who}" if who else "") + " and you only watch"
    if gmode.is_demonstration(ms):
        return "a demonstration battle started: the game plays it" \
            + (f" against a {who}" if who else "") + " and you only watch"
    return f"a battle started ({who})" if who else "a battle started"


def _battle_end_words(before: Facts, after: Facts, passed: Sequence[str] = ()) -> str:
    """"the battle ended: you won", ...; a demonstration's end says it was not the player's and
    that the party did not change (the old man's catch is his, not the player's)."""
    outcome = after.snapshot.last_battle_outcome
    if gmode.is_old_man_battle(before.mode_state):
        did = ", the old man caught the Pokémon" if outcome == "caught" else ""
        return f"the old man's catching demonstration ended{did} (his battle, not yours: your party did not change)"
    if gmode.is_demonstration(before.mode_state):
        return "the demonstration battle ended (not yours: your party did not change)"
    words = _OUTCOME_WORDS.get(outcome, "the battle ended")
    if "{" in words:
        names = _field_names(before)
        for p in passed:                        # WP2.30: the one out when it ended, not when the press began
            if p.startswith(PASSED_LAST_OUT):
                names["mine"] = "your " + p[len(PASSED_LAST_OUT):]
        words = words.format(**names)
    if after.mode_state.detail == "evolution":
        words += ", then an evolution started"
    return words


def _cursor_pp(text: str | None) -> int | None:
    """The PP left of the move under the move list's cursor (its ``PP x/y`` line), or None."""
    for line in (text or "").split("\n"):
        if line.startswith("PP ") and "/" in line:
            left = line[3:].split("/")[0]
            return int(left) if left.isdigit() else None
    return None


def _event(r: PressRecord) -> _Seg:
    """What one press did, as an unmerged segment, with what went by while it settled
    (``_passed_words``) in front."""
    seg = _event_of_press(r)
    passed = _passed_words(r)
    if passed:
        inner = _phrase(seg, {}) if seg.kind not in ("move", "blocked") else None
        if inner:
            text = f"{inner}, then {passed}" if seg.kind in ("advance", "slide") else f"{passed}, then {inner}"
            return _Seg("passed", text, button=r.button)
    return seg


def _passed_words(r: PressRecord) -> str | None:
    """A scene the press went through that neither settled reading shows: a demonstration battle
    that started and ended within the settle, or a trainer walking over after seeing the player."""
    mb, ma = r.before.mode_state, r.after.mode_state
    words = []
    if PASSED_TRAINER in r.passed and ma.detail != "trainer_approach":
        words.append("a trainer saw you and walked over to you")
    if mb.mode != BATTLE and ma.mode != BATTLE:
        if PASSED_OLD_MAN in r.passed:
            words.append("the old man's catching demonstration played out (his battle, not yours: "
                         "your party did not change)")
        elif PASSED_DEMO in r.passed:
            words.append("a demonstration battle played out (not yours: your party did not change)")
    return "; ".join(words) or None


def _event_of_press(r: PressRecord) -> _Seg:
    """A on the battle's move list names the move chosen, or says that it has no PP left (the game
    then prints "There's no PP left for this move!" and opens the move list again: no move was
    used)."""
    mb = r.before.mode_state
    if mb.detail == "naming_screen":
        seg = _naming_event(r)
        if seg is not None:
            return seg
    if mb.detail in EASY_CHAT_DETAILS:      # WP2.24
        seg = _easy_chat_event(r)
        if seg is not None:
            return seg
    if (r.button == Button.A and mb.detail == "forget_move" and r.after.mode_state.detail == "forget_move"
            and mb.debug.get("cannot_forget")):
        # WP2.29: A on an HM on the move to forget: the game writes "HM moves can't be forgotten now." in the box
        # below the moves and the list stays (Codex Terra, Dec 9, 2026, T16375: "Chose CUT, but nothing changed.")
        return _Seg("open", f'the game said "{mb.debug["cannot_forget"]}" and the list stayed open',
                    button=r.button)
    struggle = _struggle_words(r)
    if struggle is not None:
        return struggle
    encore =_encore_words(r)
    if encore is not None:
        return encore
    if r.button == Button.A and mb.detail == "battle_target_menu" and r.after.mode_state.mode == BATTLE:
        target = cursor_label(mb.text)       # WP2.26: "chose LEECH SEED on foe RAPIDASH (right)"
        if target:
            move = target_move(mb.text)
            head = f"chose {move} on {target}" if move else f"chose {target}"
            seg = _event_of(r)
            if seg.kind in ("nothing", "pressed"):
                return seg
            return _Seg("chose", _with_switch(head, r, seg), button=r.button)
    if r.button == Button.A and mb.detail == "battle_move_menu" and PASSED_FLED_FIRST in r.passed \
            and r.after.mode_state.mode != BATTLE:
        move = cursor_label(mb.text)
        if move and move != "-":       # WP7.93: the wild Pokémon fled before the move came up
            foe = _field_names(r.before)["foe"]
            return _Seg("chose", f"chose {move}, but the wild {foe} fled before it was used: the battle ended",
                        button=r.button)
    if r.button == Button.A and mb.detail == "battle_move_menu" and r.after.mode_state.mode == BATTLE:
        move = cursor_label(mb.text)
        if move and move != "-":
            if _cursor_pp(mb.text) == 0:
                return _Seg("no_pp", f"{move} has no PP left, so no move was used", button=r.button)
            seg = _event_of(r)
            if seg.kind not in ("nothing", "pressed"):
                why = _not_used_words(r) or _foe_protect_words(r)
                if why:
                    return _Seg("chose", f"chose {move}, but {why}, and {_phrase(seg, {})}", button=r.button)
                if r.before.battle is not None and r.before.battle.is_double:     # WP2.26
                    return _Seg("chose", _with_switch(f"chose {move}", r, seg), button=r.button)
                return _Seg("chose", f"chose {move} and {_phrase(seg, {})}", button=r.button)
            return seg
    run = _run_words(r)
    if run is not None:
        return run
    seg = _event_of(r)
    switch = _switch_words(r)
    if switch is None:
        kept = _kept_in_words(r, seg)
        return kept if kept is not None else seg
    # WP7.74: a send-out in place of one that had fainted uses no turn, whatever the choice of action still in RAM
    # says (it is kept from a voluntary switch earlier in the turn: Terra T10219, T11613)
    played = r.before.switch_chosen and not switch.split(";")[0].endswith(", who had fainted")
    if seg.kind == "turn" or seg.kind in ("nothing", "pressed", "screen"):
        return _Seg("switch", switch + (", and the turn played out" if played else ""), button=r.button)
    return _Seg("switch", f"{switch}, then {_phrase(seg, {})}", button=r.button)


def _with_switch(head: str, r: PressRecord, seg: _Seg) -> str:
    """``head`` (the move and its target) and what came of press ``r``; in a double battle the turn that
    press played may first send out the Pokémon its partner's SHIFT chose: "chose SAND-ATTACK on foe
    RAPIDASH (right); sent out VENUSAUR in place of SPEAROW, then battle text appeared" (WP2.26)."""
    switch = _switch_words(r)
    if switch is None:
        return f"{head} and {_phrase(seg, {})}"
    return f"{head}; {switch}, then {_phrase(seg, {})}"


def target_move(text: str | None) -> str | None:
    """The move a target choice's text aims (its first line, ``mode.TARGET_HEAD``), or None."""
    first = (text or "").split("\n", 1)[0]
    if first.startswith(gmode.TARGET_HEAD) and first.endswith(":"):
        return first[len(gmode.TARGET_HEAD):-1] or None
    return None


_PROMPT_NAME = re.compile(r"^What will (.+) do\?$")


def _menu_for(ms: ModeState) -> str | None:
    """Whose battle menu ``ms`` is, from its "What will X do?" line, or None."""
    m = _PROMPT_NAME.match((ms.text or "").split("\n", 1)[0])
    return m.group(1) if m else None


def not_used_cause(r: PressRecord) -> str | None:
    """Why the player's battler 0 did not use the move press ``r`` chose (a ``NOT_USED_WORDS`` key), or
    None (see "a move not used")."""
    return next((c for c in NOT_USED_WORDS if PASSED_NOT_USED + c in r.passed), None)


def _not_used_words(r: PressRecord) -> str | None:
    """"WARTORTLE was fully paralysed and did not move", or None when the chosen move was used."""
    cause = not_used_cause(r)
    battle = r.before.battle
    if cause is None or battle is None or len(battle.player) != 1:
        return None         # a double battle (not modelled): the press may have chosen battler 2's move
    b = battle.player[0]
    return f"{b.nickname} {NOT_USED_WORDS[cause]}" if b.battler == 0 else None


def _foe_protect_words(r: PressRecord) -> str | None:
    """"the foe's Dewgong protected itself" when the foe of a single battle was under Protect or Detect in the turn
    press ``r`` began (``PASSED_FOE_PROTECT``), else None (WP7.74: Terra T12492 and T12615 read "chose SHOCK WAVE
    and the turn played out", the game's "Foe DEWGONG protected itself!" only in the text seen)."""
    battle = r.before.battle
    if PASSED_FOE_PROTECT not in r.passed or battle is None or battle.is_double:
        return None
    foe = next((f for f in battle.opponents if not f.absent and f.species), None)
    return f"the foe's {foe.species} protected itself" if foe is not None else "the foe protected itself"


def encored_battler(facts: Facts):
    """The player's battler on the field under Encore (``party.Battler.encored_move``) in ``facts``,
    or None (WP7.36)."""
    battle = facts.battle
    if battle is None:
        return None
    return next((b for b in battle.player if not b.absent and b.encored_move), None)


def fight_under_encore(r: PressRecord):
    """The battler whose Encore made press ``r`` (A on FIGHT in the battle menu) use its move at once,
    or None. Under Encore the game skips the move list (``HandleTurnActionSelectionState``: FIGHT with
    ``gDisableStructs[battler].encoredMove`` set chooses that move), so the reading after the press is
    anything but the move list (WP7.36)."""
    mb = r.before.mode_state
    if r.button != Button.A or mb.detail != "battle_action_menu" or cursor_label(mb.text) != "FIGHT":
        return None
    if r.after.mode_state.detail == "battle_move_menu":
        return None
    return encored_battler(r.before)


def struggling_battler(facts: Facts):
    """The player's battler on the field none of whose moves has PP left, in ``facts``, or None (WP7.66): FIGHT
    then uses Struggle at once (``AreAllMovesUnusable``; Disable, Taunt and the like are not read)."""
    battle = facts.battle
    if battle is None:
        return None
    return next((b for b in battle.player if not b.absent and any(m.id for m in b.moves)
                 and all(m.pp == 0 for m in b.moves if m.id)), None)


def fight_struggles(r: PressRecord):
    """The battler whose empty moves made press ``r`` (A on FIGHT in the battle menu) use Struggle at once, or
    None: the game opens no move list then (``HandleTurnActionSelectionState`` runs ``BattleScript_NoMovesLeft``,
    "X has no moves left!", before Encore is looked at)."""
    mb = r.before.mode_state
    if r.button != Button.A or mb.detail != "battle_action_menu" or cursor_label(mb.text) != "FIGHT":
        return None
    if r.after.mode_state.detail == "battle_move_menu":
        return None
    return struggling_battler(r.before)


def _struggle_words(r: PressRecord) -> _Seg | None:
    """A on FIGHT with no PP left in any move: "chose FIGHT: VENUSAUR has no PP left in any move, so FIGHT used
    STRUGGLE at once, with no move list" and what came of it (WP7.66, as Encore's words, WP7.36). Before, the
    press read "battle text appeared", and a move chosen after it 'could not choose "CUT" because no menu is
    open' (Luna, T5165 to T5871)."""
    b = fight_struggles(r)
    if b is None:
        return None
    text = f"chose FIGHT: {b.nickname} has no PP left in any move, so FIGHT used STRUGGLE at once, with no move list"
    why = _not_used_words(r)
    if why:
        text = f"chose FIGHT: {b.nickname} has no PP left in any move, so FIGHT chose STRUGGLE at once, with no " \
               f"move list, but {why}"
    seg = _event_of(r)
    if seg.kind == "turn":
        text += ", and the turn played out"
    elif seg.kind not in ("nothing", "pressed") and not (seg.kind == "open" and seg.phrase == "battle text appeared"):
        text += f", then {_phrase(seg, {})}"
    return _Seg("chose", text, button=r.button)


def _move_named(b, name: str) -> int | None:
    """The id of battler ``b``'s move that ``name`` means, as ``match_choice`` reads a name (the whole
    name, else a name it starts, else one it is in; only one move may match), or None."""
    n = normal_name(name)
    if not n:
        return None
    names = [(m.id, normal_name(m.name)) for m in b.moves if m.id]
    for test in (lambda s: s == n, lambda s: s.startswith(n), lambda s: n in s):
        found = {i for i, s in names if test(s)}
        if found:
            return found.pop() if len(found) == 1 else None
    return None


def _encore_words(r: PressRecord) -> _Seg | None:
    """A on FIGHT under Encore: "chose FIGHT: WARTORTLE is under Encore, so FIGHT used BUBBLE at once,
    with no move list" and what came of it (WP7.36). Before, the same press read "battle text
    appeared", and a move chosen after it "could not choose "Bubble" because text is on the screen"."""
    b = fight_under_encore(r)
    if b is None:
        return None
    text = f"chose FIGHT: {b.nickname} is under Encore, so FIGHT used {b.encored_move} at once, with no move list"
    why = _not_used_words(r)
    if why:
        text = f"chose FIGHT: {b.nickname} is under Encore, so FIGHT chose {b.encored_move} at once, with no " \
               f"move list, but {why}"
    seg = _event_of(r)
    if seg.kind == "turn":
        text += ", and the turn played out"
    elif seg.kind not in ("nothing", "pressed") and not (seg.kind == "open" and seg.phrase == "battle text appeared"):
        text += f", then {_phrase(seg, {})}"
    return _Seg("chose", text, button=r.button)


@dataclass
class _NameView:
    """What the naming screen's text says (``mode._naming_text``): the name so far, its length, the
    most letters it takes, and the keyboard page."""

    name: str
    length: int
    most: int
    keyboard: str | None


def _name_view(text: str | None) -> _NameView | None:
    lines = (text or "").split("\n")
    for line in lines:
        if line.startswith(_NAME_HEAD) and line.endswith(" letters)"):
            name, _, count = line[len(_NAME_HEAD):-len(" letters)")].rpartition(" (")
            n, _, most = count.partition(" of ")
            if not (n.isdigit() and most.isdigit()):
                return None
            keyboard = next((x[len(_KEYBOARD_HEAD):] for x in lines if x.startswith(_KEYBOARD_HEAD)), None)
            return _NameView("" if int(n) == 0 else name, int(n), int(most), keyboard)
    return None


_NAME_HEAD = "Name so far: "      # the naming screen's lines (mode._naming_text)
_KEYBOARD_HEAD = "Keyboard: "


def _name_words(v: _NameView) -> str:
    name = f'"{v.name}"' if v.name else "empty"
    return f": the name is now {name} ({v.length} of {v.most} letters)"


EASY_CHAT_DETAILS = frozenset({"easy_chat", "easy_chat_yes_no"})


def _ec_said(words) -> str:
    return '"' + (" ".join(w for w in words if w) or "(no words)") + '"'


def _easy_chat_event(r: PressRecord) -> _Seg | None:
    """What a press on the Easy Chat screen did (WP2.24), from the screen's state the readings keep
    in ``debug['easy_chat']`` (``mode._easy_chat``): a word put in place or emptied, the lists of
    words opened or left, the alphabet mode, a question asked or answered, and the screen closed with
    the phrase kept or unchanged. None when the generic rows say it (a cursor move, nothing changed)."""
    mb, ma = r.before.mode_state, r.after.mode_state
    eb, ea = mb.debug.get("easy_chat"), ma.debug.get("easy_chat")
    if eb is None or mb.detail not in EASY_CHAT_DETAILS:
        return None
    btn, lb, la = r.button, cursor_label(mb.text), cursor_label(ma.text)
    noun = "profile" if eb["kind"] == 0 else "message"
    name = eb["title"] or noun.upper()
    sb = eb["state"]
    cursor = f", cursor on {la}" if la else ""
    if ma.detail not in EASY_CHAT_DETAILS or ea is None:
        # The screen closed: only YES on "Quit editing?" or on OK's question closes it.
        if sb == gmode.EC_STATE_QUIT:
            text = f"answered YES: the {name} screen closed and your {noun} was not changed"
        elif sb == gmode.EC_STATE_CONFIRM:
            if eb["words"] != eb["saved"]:
                text = f"answered YES: the {name} screen closed and your {noun} is now {_ec_said(eb['words'])}"
            else:
                text = f"answered YES: the {name} screen closed and your {noun} is still {_ec_said(eb['words'])}"
        else:
            return None
        rest = _event_of(r)
        if rest.kind not in ("nothing", "pressed", "screen") and kind(ma) == TEXT:
            text += ", then a message appeared"
        return _Seg("answer", text, button=btn)
    sa = ea["state"]
    words_b, words_a = eb["words"], ea["words"]
    if sb in (gmode.EC_STATE_QUIT, gmode.EC_STATE_DELETE_ALL, gmode.EC_STATE_CONFIRM) and sa != sb:
        answer = "YES" if btn == Button.A and lb == "YES" else "NO"
        if sb == gmode.EC_STATE_DELETE_ALL and words_a != words_b:
            return _Seg("answer", f"answered YES: every word was emptied{cursor}", button=btn)
        return _Seg("answer", f"answered {answer}: back to the {noun}{cursor}", button=btn)
    if sa in (gmode.EC_STATE_QUIT, gmode.EC_STATE_DELETE_ALL, gmode.EC_STATE_CONFIRM) and sb != sa:
        question = message_body(ma.text) or "a question"
        question = question.split("\n")[1] if question.count("\n") >= 1 else question
        how = f"chose {lb}: " if btn == Button.A and lb else ""
        return _Seg("chose", f'{how}the question "{question}" appeared, cursor on {la or "YES"}', button=btn)
    slot = eb["slot"]
    if sb == gmode.EC_STATE_WORDS and sa == gmode.EC_STATE_FIELDS and btn == Button.A:
        word = words_a[slot] if 0 <= slot < len(words_a) else None
        kept = "" if words_a == ea["saved"] else f" (kept only after OK, then YES)"
        return _Seg("chose", f'chose "{word}" for word {slot + 1}: the {noun} on screen now reads '
                             f'{_ec_said(words_a)}{kept}', button=btn)
    if sa == sb == gmode.EC_STATE_GROUPS and words_a != words_b:
        return _Seg("chose", f"emptied word {slot + 1}: the {noun} on screen now reads {_ec_said(words_a)}",
                    button=btn)
    if sb in (gmode.EC_STATE_FIELDS, gmode.EC_STATE_FOOTER) and sa == gmode.EC_STATE_GROUPS:
        how = f"chose {lb}: " if btn == Button.A and lb else ""
        return _Seg("chose", f"{how}the lists of words opened to replace word {ea['slot'] + 1}{cursor}", button=btn)
    if sb == gmode.EC_STATE_GROUPS and sa == gmode.EC_STATE_WORDS:
        return _Seg("chose", f"chose {lb}: its list of words opened{cursor}" if lb else f"a list of words opened{cursor}",
                    button=btn)
    if sb == gmode.EC_STATE_WORDS and sa == gmode.EC_STATE_GROUPS:
        return _Seg("chose", f"went back to the groups of words{cursor}", button=btn)
    if sb == gmode.EC_STATE_GROUPS and sa in (gmode.EC_STATE_FIELDS, gmode.EC_STATE_FOOTER):
        return _Seg("chose", f"went back to the {noun}{cursor}", button=btn)
    if sa == sb == gmode.EC_STATE_GROUPS and "Words by first letter:" in (ma.text or "") \
            and "Words by first letter:" not in (mb.text or ""):
        return _Seg("chose", f"the words are now listed by first letter{cursor}", button=btn)
    if sa == sb == gmode.EC_STATE_GROUPS and "Groups of words:" in (ma.text or "") \
            and "Groups of words:" not in (mb.text or ""):
        return _Seg("chose", f"the words are now listed in groups{cursor}", button=btn)
    if sb == gmode.EC_STATE_FOOTER and sa == gmode.EC_STATE_FIELDS and words_a != words_b:
        return _Seg("chose", f"every word was emptied{cursor}", button=btn)
    return None


def _naming_event(r: PressRecord) -> _Seg | None:
    """What a press on the naming screen did, read from the name and keyboard the screen's text
    gives before and after (WP7.25; until then "the screen changed"): the letters typed or deleted
    and the name now, the full name's last letter replaced (the game then moves the cursor back to
    OK), the keyboard page changed, or OK chosen and the screen closed. None when the generic rows
    say it (a cursor move, nothing changed)."""
    mb, ma = r.before.mode_state, r.after.mode_state
    vb = _name_view(mb.text)
    if vb is None:
        return None
    lb, la = cursor_label(mb.text), cursor_label(ma.text)
    if ma.detail != "naming_screen":
        if r.button != Button.A or lb != "OK button":
            return None
        closed = (f'chose OK: the naming screen closed with the name "{vb.name}"' if vb.name
                  else "chose OK: the naming screen closed with no name typed")
        rest = _event_of(r)
        if rest.kind in ("nothing", "pressed", "screen"):
            return _Seg("chose", closed, button=r.button)
        return _Seg("chose", f"{closed}, then {_phrase(rest, {})}", button=r.button)
    va = _name_view(ma.text)
    if va is None:
        return None
    if va.name != vb.name:
        seg = _Seg("name", button=r.button, tail=_name_words(va))
        if va.name.startswith(vb.name):
            seg.name_op, seg.chars = "add", va.name[len(vb.name):]
        elif vb.name.startswith(va.name):
            seg.name_op, seg.chars = "delete", vb.name[len(va.name):]
        elif len(va.name) == len(vb.name) and va.name[:-1] == vb.name[:-1]:
            seg.name_op, seg.chars = "replace", vb.name[-1] + va.name[-1]
        if seg.name_op != "delete" and la is not None and la != lb:
            seg.cursor_to = la
        return seg
    if va.keyboard != vb.keyboard and va.keyboard is not None:
        phrase = f"the keyboard changed to {va.keyboard}"
        if la is not None:
            phrase += f", cursor on {la}"
        return _Seg("keyboard", phrase, button=r.button)
    if r.button == Button.B and not va.name and la == lb:
        return _Seg("no_letter", NO_LETTER_TEXT, button=r.button)
    return None


# Ornith 9B pressed B on the empty name on 13 turns in a row (Dec 12, 2026, T112 to T125), told "nothing changed" (WP8.59)
NO_LETTER_TEXT = ("nothing changed, because B deletes the last letter and none is typed (OK closes this screen; START "
                  "moves the cursor to OK)")


def _name_phrase(s: _Seg) -> str:
    c = s.chars
    if s.name_op == "add":
        text = "typed a space" if c == " " else f'typed "{c}"'
    elif s.name_op == "delete":
        text = (f'deleted the last letter, "{c}"' if len(c) == 1
                else f'deleted the last {len(c)} letters, "{c}"')
    elif s.name_op == "replace":
        text = f'the name was full, so "{c[1]}" replaced its last letter, "{c[0]}"'
    else:
        text = "the name changed"
    text += s.tail
    if s.cursor_to:
        text += f", and the cursor moved to the {s.cursor_to}" if s.cursor_to.endswith(" button") \
            else f", and the cursor moved to {s.cursor_to}"
    return text


def _switch_words(r: PressRecord) -> str | None:
    """"sent out CHARMELEON in place of CATERPIE" when the press changed the player's Pokémon in
    battle (SHIFT or SEND OUT in the battle's party menu, also after "Will RED change POKéMON?"),
    with the foe's new Pokémon when it changed in the same press; else None. The two readings
    must each describe the battle (``Facts.battle``); names are the game's, as the menus show
    them. Whether it used the turn is ``Facts.switch_chosen`` of the reading before (the caller's)."""
    b, a = r.before, r.after
    if b.battle is None or a.battle is None or b.mode != BATTLE or a.mode != BATTLE:
        return None
    old = {x.battler: x for x in b.battle.player if not x.absent}
    dragged = {d["battler"]: d for d in foe_events(r, PASSED_DRAGGED)}
    by_slot = {m.slot: m for m in a.party if m.usable}
    words = None
    for y in a.battle.player:
        x = old.get(y.battler)
        if x is None or y.absent:
            continue
        d = dragged.get(y.battler)
        sent_slot = d["from"] if d is not None and d.get("from") in by_slot else y.party_slot   # WP7.68: Roar or
        sent = by_slot.get(sent_slot)                                                            # Whirlwind came after
        sent_pid = sent.personality if sent is not None else y.personality
        if x.personality == sent_pid:
            continue
        name = sent.nickname if sent is not None else y.nickname
        words = (f"sent out {member_name(name, sent_slot, a.party)} in place of "
                 f"{member_name(x.nickname, x.party_slot, a.party)}" + (", who had fainted" if x.hp == 0 else ""))
        break
    if words is None:
        return None
    foe = _foe_change_words(r)
    return f"{words}; {foe}" if foe else words


def member_name(nickname: str, slot: int, party: Sequence[Any]) -> str:
    """``nickname``, with "(party member N)" when another usable party member has the same name (WP7.68): with four
    DIGLETTs a switch had read "sent out DIGLETT in place of DIGLETT" (Luna, T12259). The number is the party
    member's in the facts' party list."""
    same = sum(1 for m in party if getattr(m, "usable", False) and m.nickname == nickname)
    return f"{nickname} (party member {slot + 1})" if same > 1 else nickname


def foe_events(r: PressRecord, prefix: str) -> list[dict[str, Any]]:
    """The foe's actions press ``r`` saw (``PASSED_FOE_ITEM`` or ``PASSED_DRAGGED``), in the order of their
    frames (WP7.68)."""
    out = []
    for p in r.passed:
        if p.startswith(prefix):
            try:
                out.append(json.loads(p[len(prefix):]))
            except ValueError:
                continue
    return sorted(out, key=lambda d: d.get("frame", 0))


def _foe_turn_sentences(records: list[PressRecord], end: Facts) -> list[str]:
    """What the foe did that the HP changes alone do not tell (WP7.68), in the order of the act's frames: a foe
    trainer's item, "COOLTRAINER COLBY used Hyper Potion on Tentacruel at the start of the turn." (an item is
    used before any move of its turn: ``SetActionsAndBattlersTurnOrder``), and a Pokémon of the player's dragged
    out by Roar or Whirlwind, "Foe Pidgey's WHIRLWIND dragged out DIGLETT in place of VENUSAUR.". Before, in the GPT-6
    Terra game of Dec 9, 2026 (T15959, T16045), only "Foe Tentacruel HP 5%→72%" told a Hyper Potion and
    "Foe Dewgong HP 12%→11%" a Full Restore; in the Luna game (T12277) a Whirlwind read "sent out DIGLETT in
    place of DIGLETT"."""
    events: list[tuple[int, str]] = []
    by_slot = {m.slot: m for m in end.party if m.usable}
    for r in records:
        for d in foe_events(r, PASSED_FOE_ITEM):
            who = d.get("trainer") or "The foe"
            events.append((d.get("frame", 0), f"{who} used {d.get('item')} on {d.get('foe')} at the start of the turn."))
        for d in foe_events(r, PASSED_DRAGGED):
            new, old = by_slot.get(d.get("to")), by_slot.get(d.get("from"))
            if new is None:
                continue
            tail = f" in place of {member_name(old.nickname, old.slot, end.party)}" if old is not None else ""
            whose = f"Foe {d['foe']}'s" if d.get("foe") else "The foe's"
            events.append((d.get("frame", 0), f"{whose} {d.get('move')} dragged out "
                                              f"{member_name(new.nickname, new.slot, end.party)}{tail}."))
    return [t for _, t in sorted(events, key=lambda e: e[0])]


def _foe_change_words(r: PressRecord, *, fainted: bool = False) -> str | None:
    """"the foe's Voltorb Lv 11 came out in place of Magnemite" when press ``r`` changed the foe's
    Pokémon on the field (both readings describe the battle), with ", which had fainted" when
    ``fainted`` and it had; else None."""
    b, a = r.before.battle, r.after.battle
    if b is None or a is None:
        return None
    foes = {x.battler: x for x in b.opponents if not x.absent}
    words = []
    for y in a.opponents:
        x = foes.get(y.battler)
        if x is not None and not y.absent and x.personality != y.personality:
            words.append(f"the foe's {y.species} Lv {y.level} came out in place of {x.species}"
                         + (", which had fainted" if fainted and x.hp == 0 else ""))
    return "; ".join(words) or None


def _kept_in_words(r: PressRecord, seg: _Seg) -> _Seg | None:
    """B (or A on CANCEL) on the battle's Pokémon list that the game opened itself, after "Will RED change
    POKéMON?" YES when the trainer's Pokémon fainted: the player's Pokémon stays in, the trainer sends out
    the next one, and no turn is played (WP2.22). "kept WARTORTLE in; the foe's Voltorb Lv 11 came out
    in place of Magnemite, which had fainted". Before, the generic menu-to-menu row read "the turn played
    out" because the trainer's message printed (Qwen3.8 bench trial of Dec 4, 2026, turn 2688). The list
    opened from POKéMON in the action menu prints nothing on its way back and keeps "went back to the
    battle menu"; a Pokémon sent out is ``_switch_words``. None for anything else."""
    mb, ma = r.before.mode_state, r.after.mode_state
    if mb.detail != "battle_party_menu" or mb.mode != BATTLE or ma.mode != BATTLE or not r.printed:
        return None
    if not (r.button == Button.B or (r.button == Button.A and cursor_label(mb.text) == "CANCEL")):
        return None
    b, a = r.before.battle, r.after.battle
    if b is None or a is None:
        return None
    ours_b = [x for x in b.player if not x.absent]
    ours_a = [x for x in a.player if not x.absent]
    if len(ours_b) != 1 or len(ours_a) != 1 or ours_b[0].personality != ours_a[0].personality:
        return None             # a double battle (not modelled), or the Pokémon changed after all
    words = f"kept {ours_a[0].nickname} in"
    foe = _foe_change_words(r, fainted=True)
    if foe:
        words += f"; {foe}"
    if seg.kind not in ("turn", "nothing", "pressed", "screen"):
        words += f", then {_phrase(seg, {})}"
    return _Seg("kept", words, button=r.button)


def _run_words(r: PressRecord) -> _Seg | None:
    """A on RUN in the battle's action menu that did not end the battle (WP2.22), told from RAM: "chose
    RUN, but could not get away" when the game tried to escape and failed (``PASSED_RUN_TRIED``:
    ``gBattleStruct->runTries`` went up; the foe then has its turn), "chose RUN, but there is no running
    from a trainer battle, so no turn was used" in a trainer battle (``gBattleTypeFlags``), and "chose
    RUN, but WARTORTLE could not escape, so no turn was used" when the game refused at selection in a
    wild battle (a trapped Pokémon: Mean Look, Wrap, Ingrain, Shadow Tag, Arena Trap, Magnet Pull; the
    game's message says which). An escape that worked (``PASSED_RAN_AWAY``: ``gBattleOutcome`` became
    ``B_OUTCOME_RAN``) keeps the generic words, also when the press stopped on "Got away safely!" with the
    battle still open ("battle text appeared", then "you got away from the battle"). Before, a failed
    escape read "chose RUN: battle text appeared" and then the foe's attack, as if the run had been
    something else (Qwen3.8 bench trial of Dec 4, 2026, turn 2755: "Can't escape!"). None when the
    battle ended (the generic words say "you got away from the battle") or nothing came of the press."""
    mb, ma = r.before.mode_state, r.after.mode_state
    if r.button != Button.A or mb.detail != "battle_action_menu" or cursor_label(mb.text) != "RUN":
        return None
    if mb.mode != BATTLE or ma.mode != BATTLE or gmode.is_demonstration(mb):
        return None
    seg = _event_of(r)
    quiet = seg.kind in ("nothing", "pressed", "screen") or (
        seg.kind == "open" and seg.phrase == "battle text appeared")
    if PASSED_RAN_AWAY in r.passed:     # stopped on "Got away safely!", the battle still open: the rows say it
        return None
    if PASSED_RUN_FAILED in r.passed:
        text = "chose RUN, but could not get away"
        if seg.kind == "turn":
            return _Seg("chose", text + ", and the turn played out", button=r.button)
    else:
        if not r.printed and kind(ma) != TEXT:
            return None         # the press was not taken: nothing to tell but what the rows say
        battle = r.before.battle
        if battle is not None and battle.is_trainer:
            text = "chose RUN, but there is no running from a trainer battle, so no turn was used"
        else:
            ours = [x for x in battle.player if not x.absent] if battle is not None else []
            who = ours[0].nickname if len(ours) == 1 else "your Pokémon"
            text = f"chose RUN, but {who} could not escape, so no turn was used"
        if seg.kind == "turn":
            return _Seg("chose", text, button=r.button)
    if not quiet:
        text += f", then {_phrase(seg, {})}"
    return _Seg("chose", text, button=r.button)


def _ending_words(mb: ModeState, ma: ModeState) -> str | None:
    """What a press did around the Hall of Fame and the end credits (WP7.88), or None: their scenery maps are no
    places entered (Terra T32155 to T32205: "entered Viridian City", "Pewter City", ...)."""
    if ma.detail == "credits":
        end = ", and now THE END is on the screen" if ma.idle else ""
        if mb.detail == "credits":
            return "the end credits went on" + end
        return "the end credits began" + end
    if mb.detail == "credits":
        if ma.detail == "title_screen":
            return "the end credits ended, and the game restarted from its title screen"
        return "the end credits ended"
    if ma.detail == "hall_of_fame" and mb.detail != "hall_of_fame":
        return "the Hall of Fame began" + (": it waits for A" if ma.idle else "")
    if ma.detail == mb.detail == "hall_of_fame" and ma.idle and not mb.idle:
        return "the Hall of Fame went on, and now it waits for A"
    return None


def _event_of(r: PressRecord) -> _Seg:
    b, a, btn = r.before, r.after, r.button
    mb, ma = b.mode_state, a.mode_state
    sb, sa = b.snapshot, a.snapshot
    if r.spoke is not None:                                             # item 123
        return _Seg("open", f"a message from {r.spoke} appeared and closed by itself", button=btn)
    ending = _ending_words(mb, ma)
    if ending is not None:
        return _Seg("open", ending, button=btn)
    if (sb.map_group, sb.map_num) != (sa.map_group, sa.map_num):
        where = getattr(a, "place", a.location) + (", the place you just left" if r.back else "")
        if mb.detail == "fly_map":       # A on the Fly map (WP2.28): the player was flown there
            return _Seg("map", f"flew to {where} and landed at ({sa.x},{sa.y})", button=btn, runs={r.run})
        if r.fell is not None and (r.walk is None or r.fell[0] == "ice"):   # a walk to a hole says so itself (WP7.74)
            return _Seg("map", f"{_fell_words(r.fell)} {where}", button=btn, runs={r.run})
        return _Seg("map", f"entered {where}", button=btn, runs={r.run})
    if r.sign is not None:
        return _Seg("sign", f"walked into the sign at ({r.sign[0]},{r.sign[1]}) and read it", button=btn)
    if mb.mode != ma.mode:
        if ma.mode == BATTLE and _battle_on(b):
            # WP7.93: gMain.inBattle was already set (a screen of a battle under way, such as the evolution scene's):
            # nothing started, so the battle's lines (stale) are not named as a new foe
            return _Seg("open", "the battle screen came back", button=btn)
        if ma.mode == BATTLE:
            return _Seg("battle_start", _battle_start_words(a), button=btn)
        if mb.mode == BATTLE:
            return _Seg("battle_end", _battle_end_words(b, a, r.passed), button=btn)
        if ma.mode == OVERWORLD:
            if mb.detail in _PLACE_WORDS or mb.detail == "save_dialog":
                return _Seg("close", "the menu closed and you can move", button=btn)
            if kind(mb) in (TEXT, QUESTION):
                return _Seg("close", "the dialog closed and you can move", button=btn)
            return _Seg("close", "you can move again", button=btn)
        # overworld -> other
        phrase = _OPEN_WORDS.get(ma.detail, "the screen changed")
        if r.settle.how == "quiet":     # a screen waiting on a task the reader does not know
            phrase = "a screen the harness cannot read opened"
        label = cursor_label(ma.text)
        if ma.detail in ("start_menu", "tm_case") and label:     # tm_case: SELECT on a registered TM Case
            phrase += f", cursor on {label}"
        return _Seg("open", phrase, button=btn)
    kb, ka = kind(mb), kind(ma)
    if kb == FIELD and ka == FIELD:
        if btn in DIRECTIONS:
            dx, dy = DIRECTIONS[btn]
            moved = (sa.x - sb.x, sa.y - sb.y)
            if r.slide is not None:
                return _Seg("slide", _slide_phrase(r.slide, btn), button=btn, runs={r.run})
            if r.push is not None:
                return _Seg("push", _push_phrase(r.push), button=btn, runs={r.run})
            if r.ride is not None:
                text = _ride_phrase(r)
                if text is not None:
                    return _Seg("other", text, button=btn, runs={r.run})
            if r.roll is not None:
                return _Seg("other", _roll_phrase(r), button=btn, runs={r.run})
            if moved == (0, 0):
                return _Seg("blocked", button=btn, blocked_at=(sa.x, sa.y),
                            turned=sb.facing != sa.facing, runs={r.run})
            if moved == (dx, dy):
                return _Seg("move", button=btn, tiles=1, runs={r.run})
            if moved == (2 * dx, 2 * dy) and _hopped(r):
                return _Seg("move", button=btn, tiles=2, ledge=True, runs={r.run})
            return _Seg("other", _moved_to_phrase(r), button=btn)
        if sb.facing != sa.facing:
            return _Seg("other", f"turned to face {sa.facing}", button=btn)
        return _Seg("nothing", button=btn, buttons=[btn])
    # same coarse mode, not walking
    party = _party_menu_event(r)
    if party is not None:
        return party
    tm = _tm_case_event(r)          # WP2.20
    if tm is not None:
        return tm
    moves = _summary_moves_event(r)     # item 137
    if moves is not None:
        return moves
    berry = _berry_pouch_event(r)   # WP2.29
    if berry is not None:
        return berry
    box = _box_event(r)             # WP2.30
    if box is not None:
        return box
    dex = _dex_event(r)             # WP7.84
    if dex is not None:
        return dex
    if ka == QUESTION and not (kb == QUESTION and message_body(ma.text) == message_body(mb.text)):
        phrase = _OPEN_WORDS.get(ma.detail, "a question appeared")
        if kb == QUESTION and btn == Button.A and cursor_label(mb.text):
            phrase = f"answered {cursor_label(mb.text)}, then {phrase}"
        elif kb == QUESTION and btn == Button.B and mb.detail in YES_NO_DETAILS:    # "Stop trying to teach X?"
            phrase = f"answered NO, then {phrase}"
        return _Seg("open", phrase, button=btn)
    if kb == QUESTION and ka == MENU_KIND and btn == Button.B and mb.detail in BACK_OUT_QUESTIONS:
        phrase = f"went back to {_PLACE_WORDS.get(ma.detail, 'the previous menu')}"
        label = cursor_label(ma.text)
        if label:
            phrase += f", cursor on {_short_label(label)}"
        return _Seg("open", phrase, button=btn)
    if kb == QUESTION and ka != QUESTION:
        label = cursor_label(mb.text)
        if btn == Button.A and label:
            ans = f"answered {label}"
        elif btn == Button.B:
            ans = "answered NO" if mb.detail in ("yes_no", "save_dialog", "battle_yes_no") else "backed out"
        else:
            ans = "the question closed"
        if ma.detail == "naming_screen" and ans == "answered YES":   # the app's first game, item 3: a nickname's YES
            ans += ": the naming screen opened"
        # "Will RED change POKéMON?" YES, "Use next POKéMON?" YES; WP2.29: a trade's "Want to trade it for my X?" YES
        if ma.detail == "battle_party_menu" or (mb.detail == "yes_no" and ma.detail == "party_menu"
                                                and ans == "answered YES"):
            ans += f", then {_OPEN_WORDS[ma.detail]}"
            if cursor_label(ma.text):
                ans += f", cursor on {_short_label(cursor_label(ma.text))}"
        return _Seg("answer", ans, button=btn)
    if ma.mode == BATTLE and r.printed and kb == MENU_KIND and ka == MENU_KIND:
        return _Seg("turn", "the turn played out", button=btn)
    if ma.mode == BATTLE and r.printed and kb == MENU_KIND and ka == TEXT and ma.detail != "dialog":
        return _Seg("open", "battle text appeared", button=btn)
    if kb == ka == TEXT:
        if box_text(ma) != box_text(mb) or r.printed or ma.detail != mb.detail:
            return _Seg("advance", button=btn, buttons=[btn])
        if box_text(ma) is None:      # a box the reader cannot read (the level-up stats box)
            return _looked(r)
        return _Seg("nothing", button=btn, buttons=[btn], on_text=btn not in (Button.A, Button.B))
    if ma.detail == "battle_action_menu" and not r.printed and _menu_for(ma) \
            and ((btn == Button.A and mb.detail in ("battle_move_menu", "battle_target_menu"))
                 or (mb.detail == ma.detail and _menu_for(mb) not in (None, _menu_for(ma)))):
        # WP2.26: a double battle's menu for the other Pokémon (after its partner's move and target were
        # chosen), or back to the first one's (B on the second's menu): it had read "went back to the battle
        # menu", or a cursor move, whoever it was for
        label = cursor_label(ma.text)
        if btn == Button.B:
            phrase = f"went back to the battle menu for {_menu_for(ma)}"
        else:
            phrase = f"the battle menu opened for {_menu_for(ma)}"
        return _Seg("open", phrase + (f", cursor on {_short_label(label)}" if label else ""), button=btn)
    if ma.detail == "battle_action_menu" and mb.detail == "party_submenu" and btn == Button.A \
            and cursor_label(mb.text) == "SHIFT" and _menu_for(ma) and r.before.battle is not None \
            and r.before.battle.is_double and not r.printed:
        # WP7.74: in a double battle SHIFT for the first Pokémon queues the switch and the menu asks for the second;
        # it had read "went back to the battle menu", and Qwen chose the switch again until "BLASTOISE has already
        # been selected." (T15938 to T15951)
        who = (mb.text or "").split("\n", 1)[0].split(" Lv")[0].strip()
        label = cursor_label(ma.text)
        return _Seg("open", f"the switch to {who} is chosen for this turn, and the battle menu opened for "
                            f"{_menu_for(ma)}" + (f", cursor on {_short_label(label)}" if label else ""), button=btn)
    if kb == ka == QUESTION or (kb == ka == MENU_KIND and ma.detail == mb.detail):
        return _menu_move(r)
    if ka == MENU_KIND and ma.detail != mb.detail:
        if btn == Button.B or ma.detail in ("battle_action_menu", "start_menu"):
            place = _PLACE_WORDS.get(ma.detail, "the previous menu")
            phrase = f"went back to {place}"
        else:
            phrase = _OPEN_WORDS.get(ma.detail, "a menu opened")
        label = cursor_label(ma.text)
        if label:
            phrase += f", cursor on {_short_label(label)}"
        return _Seg("open", phrase, button=btn)
    if ka == TEXT and kb != TEXT:
        return _Seg("open", "a message appeared", button=btn)
    return _looked(r)


_ORDINALS = ("first", "second", "third", "fourth", "fifth", "sixth")


def _party_menu_event(r: PressRecord) -> _Seg | None:
    """What A or B did between the party menu's own screens, where the generic menu rows say
    too little: SWITCH chosen ("Move to where?"), the two Pokémon that changed places, a move
    cancelled, and CANCEL chosen in the submenu. None for anything else."""
    mb, ma = r.before.mode_state, r.after.mode_state
    label = cursor_label(ma.text)
    cursor = f", cursor on {_short_label(label)}" if label else ""
    if mb.detail == "party_submenu" and ma.detail == "party_reorder":
        moving = ma.debug.get("moving") or "the Pokémon"
        return _Seg("open", f"the game asks \"Move to where?\": choose where to move {moving}{cursor}",
                    button=r.button)
    if mb.detail == "party_reorder" and ma.detail == "party_menu":
        before = [m.personality for m in r.before.party if m.usable]
        after = [m for m in r.after.party if m.usable]
        if len(before) != len(after):
            return None         # a slot read mid-update: say only what the menu rows can
        moved = [i for i, (pid, m) in enumerate(zip(before, after)) if pid != m.personality]
        if len(moved) == 2:
            i, j = moved
            first, second = after[i].nickname, after[j].nickname
            return _Seg("open", f"{first} and {second} changed places: {first} is now {_ORDINALS[i]} "
                                f"and {second} {_ORDINALS[j]}", button=r.button)
        if not moved:
            moving = mb.debug.get("moving") or "the Pokémon"
            return _Seg("open", f"the move of {moving} was cancelled, nothing changed places{cursor}",
                        button=r.button)
        return None
    if (mb.detail == "party_submenu" and ma.detail in ("party_menu", "battle_party_menu")
            and r.button == Button.A and cursor_label(mb.text) == "CANCEL"):
        return _Seg("open", f"went back to the Pokémon list{cursor}", button=r.button)
    if (mb.detail == "dialog" and mb.mode == ma.mode and ma.detail in ("party_menu", "battle_party_menu")
            and kind(mb) == TEXT):
        # a message the party menu printed ("CHARMELEON is already in battle!") closed
        return _Seg("open", f"the message closed, back to the Pokémon list{cursor}", button=r.button)
    if mb.detail == ma.detail == "party_submenu" and _entries(mb.text) != _entries(ma.text):
        # ITEM opens GIVE / TAKE / CANCEL in the same box; B or its CANCEL goes back
        if r.button == Button.A and cursor_label(mb.text) not in (None, "CANCEL"):
            return _Seg("open", f"chose {cursor_label(mb.text)}: its entries "
                                f"{', '.join(_entries(ma.text))} are shown{cursor}", button=r.button)
        return _Seg("open", f"went back to the Pokémon submenu{cursor}", button=r.button)
    return None


def _summary_moves_event(r: PressRecord) -> _Seg | None:
    """What A or B did on the summary's list of moves (item 137): the cursor put on the moves and taken off them, a
    move picked up, put down, or changing places with another. None for anything else."""
    mb, ma, btn = r.before.mode_state, r.after.mode_state, r.button
    if not mb.detail == ma.detail == "summary" or mb.text is None or ma.text is None \
            or btn not in (Button.A, Button.B):
        return None
    lb, la = cursor_label(mb.text), cursor_label(ma.text)
    was, now = mb.debug.get("picked"), ma.debug.get("picked")
    if la and not lb:
        return _Seg("open", f"a cursor appeared on the moves, on {_short_label(la)}", button=btn)
    if lb and not la:
        return _Seg("open", "went back to the page without a cursor", button=btn)
    if now and not was:
        return _Seg("open", f"picked up {now}, to change places with another move", button=btn)
    if was and not now:
        if btn == Button.A and _entries(mb.text) != _entries(ma.text):
            return _Seg("open", f"{was} and {_short_label(lb)} changed places", button=btn)
        return _Seg("open", f"put {was} down, and no move changed places", button=btn)
    return None


_TEACHING = re.compile(r"^Teaching (.+)\.$", re.MULTILINE)   # the TM-mode party menu's line (mode._party_menu_text)


def _tm_case_event(r: PressRecord) -> _Seg | None:
    """What A or B did on the way into, through and out of the TM Case (WP2.20), where the generic rows
    say "answered OPEN" or "a message appeared": the case opened (with the TM under the cursor), a TM
    chosen and its USE / GIVE / EXIT box, USE and the Pokémon list it opens to teach the TM, the way back
    to the case, the case closed, the move chosen to forget before the item scene. None otherwise."""
    mb, ma, btn = r.before.mode_state, r.after.mode_state, r.button
    lb, la = cursor_label(mb.text), cursor_label(ma.text)
    cursor = f", cursor on {_short_label(la)}" if la else ""
    if ma.detail == "tm_case" and ma.text is not None:
        if mb.detail == "bag_submenu" and btn == Button.A:
            return _Seg("open", f"chose {lb or 'OPEN'}: the TM Case opened{cursor}", button=btn)
        if mb.detail == "tm_case_submenu":
            return _Seg("open", f"went back to the TM Case's list{cursor}", button=btn)
        if kind(mb) == TEXT and btn in (Button.A, Button.B):
            return _Seg("open", f"the message closed, back to the TM Case's list{cursor}", button=btn)
        if (mb.detail == "party_menu" and _TEACHING.search(mb.text or "")
                and (btn == Button.B or (btn == Button.A and lb == "CANCEL"))):
            return _Seg("open", f"the Pokémon list closed, back to the TM Case{cursor}", button=btn)
    if mb.detail == "tm_case" and ma.detail == "tm_case_submenu" and btn == Button.A:
        entries = ", ".join(_entries(ma.text))
        return _Seg("open", f"chose {_no_quantity(lb) if lb else 'a TM'}: its box opened ({entries}){cursor}",
                    button=btn)
    teaching = _TEACHING.search(mb.text or "") if mb.detail == "party_menu" else None
    if teaching and btn == Button.A and lb and lb != "CANCEL" and ma.detail != "party_menu":
        if ma.detail == "item_scene":
            what = "the TM scene started"
        elif kind(ma) == TEXT:
            what = "a message appeared"
        else:
            what = _OPEN_WORDS.get(ma.detail, "the screen changed")
        return _Seg("open", f"chose {_short_label(lb)} to learn {teaching.group(1)}: {what}", button=btn)
    if mb.detail == "tm_case" and ma.detail in ("bag", "battle_bag") and btn in (Button.A, Button.B):
        return _Seg("open", f"the TM Case closed, back to the bag{cursor}", button=btn)
    if mb.detail == "tm_case_submenu" and ma.detail == "party_menu" and btn == Button.A and lb == "USE":
        teaching = _TEACHING.search(ma.text or "")
        what = f" to teach {teaching.group(1)}" if teaching else ""
        return _Seg("open", f"chose USE: the Pokémon list opened{what}{cursor}", button=btn)
    if mb.detail == "forget_move" and ma.detail == "item_scene" and btn == Button.A and lb:
        return _Seg("open", f"chose {lb} as the move to forget, and the TM scene started", button=btn)
    return None


def _box_view(ms: ModeState):
    """The ``boxes.BoxView`` of a reading on the PC's box screens (``debug["pc_box"]``), or None."""
    return ms.debug.get("pc_box")


def _box_moved(b, a, stored: bool = False) -> list[str]:
    """What changed place between two readings of the box screen (WP2.30), in the game's terms: "withdrew PIKACHU Lv3
    from BOX1: it is now party member 4", "stored X in BOX4 (row 1, column 2)", "picked up X from BOX7 (...)", "put X
    down in BOX7 (...)", "released X", and for MOVE ITEMS the items that changed holder. ``stored``: the press
    answered "which box"."""
    names = {**(a.names or {}), **(b.names or {})}

    def places(v):
        out = {pid: ("box",) + at for pid, at in (v.stored or {}).items()}
        out.update({m.personality: ("party", i) for i, m in enumerate(v.party) if m is not None})
        if v.hand is not None:
            out[v.hand.personality] = ("hand",)
        return out

    if b.group == 2 or a.group == 2:       # several picked up or put down together
        if b.group == a.group:
            return []
        return ["picked up the Pokémon chosen together" if a.group == 2 else "put the Pokémon down"]
    mons = {m.personality: m for v in (b, a) for m in (*v.slots, *v.party, v.hand) if m is not None}
    was, now = places(b), places(a)

    def at(place) -> str:
        if place[0] == "party":
            return f"party place {place[1] + 1}"
        return f"{names.get(place[1], f'box {place[1] + 1}')} ({slot_words(place[2])})"

    out = []
    # a Pokémon put down first, then one picked up (SHIFT does both)
    for pid in sorted(was, key=lambda p: was[p][0] != "hand"):
        old, new = was[pid], now.get(pid)
        if old == new or (new is not None and old[0] == new[0] == "party"):     # the party closing up is not a move
            continue
        mon = mons.get(pid)
        who = mon.text if mon is not None else "a Pokémon"
        if new is None:
            out.append(f"released {who}" if a.option != 3 else f"{who} is gone")
        elif new[0] == "hand":
            out.append(f"picked up {who} from {'the party' if old[0] == 'party' else at(old)}")
        elif old[0] == "hand":
            out.append(f"put {who} down: it is now party member {new[1] + 1}" if new[0] == "party"
                       else f"{'stored' if stored else 'put'} {who}{'' if stored else ' down'} in {at(new)}")
        elif new[0] == "party":
            out.append(f"withdrew {who} from {names.get(old[1], f'box {old[1] + 1}')}: it is now party member {new[1] + 1}")
        elif old[0] == "party":
            out.append(f"stored {who} in {at(new)}")
        else:
            out.append(f"moved {who} from {at(old)} to {at(new)}")
    for pid, place in now.items():         # out of the hand's reach only when a reading caught it half way
        if pid not in was and pid in mons and place[0] != "hand":
            out.append(f"{mons[pid].text} is now at {at(place)}")
    held = {m.personality: m.item for m in (*b.slots, *b.party) if m is not None}
    for m in (*a.slots, *a.party):
        if m is None or m.personality not in held or held[m.personality] == m.item:
            continue
        if held[m.personality]:
            out.append(f"{m.text} no longer holds {held[m.personality]}")
        if m.item:
            out.append(f"{m.text} now holds {m.item}")
    return out


def _box_event(r: PressRecord) -> _Seg | None:
    """What a press did on the PC's box screens (WP2.30), or None off them. Until then every press there read "the
    screen changed" or "little visible change" (Terra T17804 to T17829, T17916 to T17953, T18481 to T18522)."""
    mb, ma, btn = r.before.mode_state, r.after.mode_state, r.button
    b, a = _box_view(mb), _box_view(ma)
    if a is not None and b is None and ma.detail == "pc_box":
        if mb.detail == "pc_storage_menu":
            n = a.filled
            return _Seg("open", f"{_OPEN_WORDS['pc_box']}: {a.name}, " + ("empty" if not n else f"{n} of 30 slots taken"),
                        button=btn)
        return _Seg("open", "went back to the boxes", button=btn)
    if a is None or b is None:
        return None
    moved = _box_moved(b, a, mb.detail == "pc_which_box")
    if ma.detail == "yes_no" and mb.detail != "yes_no":
        chose = f"chose {cursor_label(mb.text)}, then " if mb.detail == "pc_box_menu" and btn == Button.A else ""
        return _Seg("open", f"{chose}{_OPEN_WORDS['yes_no']}", button=btn)
    if mb.detail == "yes_no":
        ans = "answered NO" if btn == Button.B else f"answered {cursor_label(mb.text)}" if btn == Button.A else None
        if ans is None or ma.detail == "yes_no":
            return None
        return _Seg("answer", ans + (": " + " and ".join(moved) if moved else ""), button=btn)
    if ma.detail == "dialog":
        if mb.detail == "dialog":
            return None
        tail = f": {' and '.join(moved)}" if moved else ""
        return _Seg("open", "a message appeared" + tail, button=btn)
    chose = cursor_label(mb.text) if mb.detail == "pc_box_menu" and btn == Button.A else None
    if moved:
        return _Seg("open", " and ".join(moved), button=btn)
    if ma.detail == mb.detail == "pc_which_box":
        if mb.debug.get("which_box") == ma.debug.get("which_box"):
            return _Seg("nothing", button=btn, buttons=[btn])
        return _Seg("cursor", f"the box shown is now {ma.debug.get('which_box')}", button=btn)
    if ma.detail == "pc_which_box":
        return _Seg("open", (f"chose {chose}, then " if chose else "") + f"{_OPEN_WORDS['pc_which_box']}, "
                            f"showing {ma.debug.get('which_box')}", button=btn)
    if ma.detail == "pc_box_menu":
        marks = any(e.startswith("circle: ") for e in _entries(ma.text))
        if mb.detail == "pc_box_menu" and (marks and any(e.startswith("circle: ") for e in _entries(mb.text))
                                           or _entries(mb.text) == _entries(ma.text)):
            return _menu_move(r)
        mon = a.under() if a.area != 2 else None
        if a.hand is not None:
            mon = a.hand
        what = "the marking box" if marks else f"the choices for {mon.text}" if mon is not None and "JUMP" not in _entries(ma.text) else "the box's choices"
        return _Seg("open", f"{what} opened, cursor on {cursor_label(ma.text)}", button=btn)
    if ma.detail != "pc_box":
        return None
    if a.box != b.box:
        n = a.filled
        return _Seg("pocket", f"the box shown is now {a.name}, " + ("empty" if not n else f"{n} of 30 slots taken"), button=btn)
    if a.quick != b.quick:
        return _Seg("value", f"picking up at once is now {'on' if a.quick else 'off'}", button=btn)
    if a.hand_item != b.hand_item:
        return _Seg("open", f"the item in hand is now {a.hand_item}" if a.hand_item else f"{b.hand_item} left the hand",
                    button=btn)
    if a.name != b.name:
        return _Seg("open", f"the box is now named {a.name}", button=btn)
    opened = "" if a.party_open == b.party_open else "the party's column opened" if a.party_open \
        else "the party's column closed"
    if (a.area, a.pos) != (b.area, b.pos):
        if opened:
            return _Seg("open", f"{opened} and the cursor went to {a.where()}", button=btn)
        return _Seg("cursor", f"cursor is now on {a.where()}", button=btn)
    if opened:
        return _Seg("open", opened, button=btn)
    if mb.detail in BOX_SCREENS and mb.detail != "pc_box":
        return _Seg("open", "went back to the boxes", button=btn)
    if mb.detail == "dialog":
        return _Seg("open", "the message closed, back to the boxes", button=btn)
    return _Seg("nothing", button=btn, buttons=[btn])


def _berry_pouch_event(r: PressRecord) -> _Seg | None:
    """A or B in the Berry Pouch (WP2.29), where the generic rows say "the berry's box opened" or "the bag opened": a
    berry chosen and the box it opens, and the pouch closed, back to the bag; and A on the Pokémon an in-game trade
    asked for ("chose SPEAROW: the trade started", where the generic row said "a message appeared"). None
    otherwise."""
    mb, ma, btn = r.before.mode_state, r.after.mode_state, r.button
    lb, la = cursor_label(mb.text), cursor_label(ma.text)
    cursor = f", cursor on {_short_label(la)}" if la else ""
    if mb.detail == "berry_pouch" and ma.detail == "berry_pouch_submenu" and btn == Button.A:
        entries = ", ".join(_entries(ma.text))
        return _Seg("open", f"chose {_no_quantity(lb) if lb else 'a berry'}: its box opened ({entries}){cursor}",
                    button=btn)
    if mb.detail == "berry_pouch" and ma.detail in ("bag", "battle_bag") and btn in (Button.A, Button.B):
        return _Seg("open", f"the Berry Pouch closed, back to the bag{cursor}", button=btn)
    if mb.detail == "party_menu" and ma.detail == "trade" and btn == Button.A and lb:
        return _Seg("open", f"chose {_short_label(lb)}: the trade started", button=btn)     # an in-game trade
    return None


def _dex_event(r: PressRecord) -> _Seg | None:
    """Which of the Pokédex's screens a press brought up (``ModeState.debug["dex"]``, WP7.84): the data page and the
    AREA page of a species had read the same, so A and B between them were told as "Nothing changed", and a list or a
    habitat that opened as a cursor move. None for a press that stayed on one screen, which the menu rows tell."""
    mb, ma, btn = r.before.mode_state, r.after.mode_state, r.button
    if ma.detail != "pokedex" or mb.mode != ma.mode:
        return None
    b, a = mb.debug.get("dex"), ma.debug.get("dex")
    if mb.detail != "pokedex":
        return _Seg("open", "the Pokédex opened", button=btn) if a == ("contents", None) else None
    if b is None or a is None or b == a or (b[0] == a[0] and a[0] in ("contents", "list")):
        return None
    screen, name = a
    if name is None and screen != "contents":
        return None
    label = cursor_label(ma.text)
    cursor = f", cursor on {label}" if label else ""
    if screen == "area":
        phrase = f"the AREA page of {name} is shown now"
    elif screen == "data":
        if b[0] == "area":
            phrase = f"went back to the data page of {name}"
        else:
            phrase = f"the data page of {name} " + ("is shown now" if b[0] == "data" else "opened")
    elif screen == "habitat":
        phrase = {"contents": f"the habitat page opened: {name}", "habitat": f"the page shown is now {name}"}.get(
            b[0], f"went back to the habitat page: {name}" if b[0] != "list" else f"its habitat page opened: {name}") + cursor
    elif screen == "list":
        phrase = ("the Pokémon list opened" if b[0] == "contents" else "went back to the Pokémon list") + cursor
    else:
        phrase = f"went back to the table of contents{cursor}"
    return _Seg("open", phrase, button=btn)


def _no_quantity(label: str) -> str:
    """A list entry without the quantity the list shows after it ("TM39 ROCK TOMB x1")."""
    return re.sub(r" x\d+$", "", label)


def _entries(text: str | None) -> list[str]:
    """The entries of a one-column menu text (lines that start with ``> `` or two spaces)."""
    return [line[2:].strip() for line in (text or "").split("\n") if line.startswith(("> ", "  "))]


def _events(r: PressRecord) -> list[_Seg]:
    """What one press did, as unmerged segments: ``_event``, with the step a direction press
    made on the way (before a battle, a dialog, a sign, a scene; after a sign's text closed
    because the player walked away from it, which the game allows) or the turn it made before a
    battle or a dialog. A step over the map's edge is a move into the new place."""
    seg = _event(r)
    if r.button not in DIRECTIONS or seg.kind in ("move", "blocked", "other", "nothing", "slide", "push"):
        return [seg]
    d = _DIR_WORD[r.button]
    if seg.kind == "map":
        if r.off_edge:
            return [_Seg("move", button=r.button, tiles=1, runs={r.run}, into=seg.phrase.removeprefix("entered "))]
        return [seg]
    sb, sa = r.before.snapshot, r.after.snapshot
    dx, dy = DIRECTIONS[r.button]
    moved = (sa.x - sb.x, sa.y - sb.y)
    if r.slide is not None and seg.kind != "close":
        # a slide that a trainer's sight, a battle or a script ended (WP7.60)
        return [_Seg("slide", _slide_phrase(r.slide, r.button), button=r.button, runs={r.run}), seg]
    if r.push is not None and seg.kind != "close":
        # a push that a script ended (a Victory Road switch) or a battle followed (WP7.61)
        return [_Seg("push", _push_phrase(r.push), button=r.button, runs={r.run}), seg]
    if moved == (dx, dy):
        lead = _Seg("move", button=r.button, tiles=1, runs={r.run})
    elif moved == (2 * dx, 2 * dy) and _hopped(r):
        lead = _Seg("move", button=r.button, tiles=2, ledge=True, runs={r.run})
    elif moved == (0, 0) and sb.facing != sa.facing and seg.kind in ("battle_start", "open"):
        lead = _Seg("turn", f"turned {d}", button=r.button)    # also after walking away from a sign's text
    else:
        if seg.kind == "sign":
            seg.phrase += ", without moving"
        return [seg]
    if seg.kind == "close":
        return [seg, lead]
    if seg.kind == "sign":
        x, y = r.sign
        seg.phrase = f"read the sign at ({x},{y}) by walking into it"
    return [lead, seg]


def _menu_move(r: PressRecord) -> _Seg:
    mb, ma = r.before.mode_state, r.after.mode_state
    lb, la = cursor_label(mb.text), cursor_label(ma.text)
    if mb.text is not None and ma.text is not None:
        if mb.text == ma.text:
            return _Seg("nothing", button=r.button, buttons=[r.button])
        qb, qa = _quantity(mb.text), _quantity(ma.text)
        if qa is not None and qb is not None:
            if qa == qb:
                return _Seg("nothing", button=r.button, buttons=[r.button])
            return _Seg("value", f"the amount is now {qa}", button=r.button)
        pb, pa = _pocket_name(mb.text), _pocket_name(ma.text)
        if pb is not None and pa is not None and pb != pa:
            phrase = f"the pocket changed to {pa}"
            if la is not None:
                phrase += f", cursor on {_short_label(la)}"
            return _Seg("pocket", phrase, button=r.button)
        if _other_list(mb, ma, r.button):
            return _Seg("open", f"the list changed, now with {', '.join(_entries(ma.text))}; cursor on {la}",
                        button=r.button)
        if la is not None and lb is not None and la != lb:
            key_b, key_a = lb.split(":")[0], la.split(":")[0]
            if ":" in la and key_a == key_b:
                return _Seg("value", f"{key_a} is now{la.split(':', 1)[1]}", button=r.button)
            return _Seg("cursor", f"cursor is now on {_short_label(la)}", button=r.button)
        return _Seg("screen", button=r.button, buttons=[r.button])
    # A menu the reader has no text for (bag, submenus, summary, trainer card).
    return _looked(r)


def _looked(r: PressRecord) -> _Seg:
    """For screens without readable text: claim only what the control state and picture show."""
    if r.look == "changed" or r.changed:
        return _Seg("screen", button=r.button, buttons=[r.button])
    if r.look == "same":
        return _Seg("nothing", button=r.button, buttons=[r.button])
    return _Seg("pressed", button=r.button, buttons=[r.button])


_QUANTITY_HEAD = "Quantity: x"      # the amount line of a quantity box (mode._buy_menu, mode._bag_quantity_text)


def _quantity(text: str | None) -> str | None:
    """The amount a quantity box shows, with its price if it has one: ``6 (¥1800)``, or None."""
    for line in (text or "").split("\n"):
        if line.startswith(_QUANTITY_HEAD):
            amount, _, price = line[len(_QUANTITY_HEAD):].partition(", ")
            if not amount.isdigit():
                return None
            return f"{int(amount)} ({price})" if price else str(int(amount))
    return None


_POCKET_HEAD = "Bag pocket: "      # the first line of the bag's text (mode._bag_text)


def _pocket_name(text: str | None) -> str | None:
    """The bag pocket a bag text names (without the arrows beside it), or None."""
    if text is None or not text.startswith(_POCKET_HEAD):
        return None
    name = text.split("\n", 1)[0][len(_POCKET_HEAD):]
    return name.removeprefix("< ").removesuffix(" >")


def _short_label(label: str) -> str:
    return label.split(" Lv")[0] if " Lv" in label else label


def _battle_changes(first: Facts | None, last: Facts | None, foe_told: bool = False,
                    fainted: frozenset[int] = frozenset()) -> str | None:
    """HP changes on both sides between two battle readings of the same battle. When the player's
    Pokémon in a battler slot changed (a switch), the one sent out is compared with its party entry
    in ``first`` and the one called back with its party entry in ``last`` (WP7.41: Magikarp sent out
    took a Scratch, 17→14, and the switch's result did not say so; Qwen T2654, T2668). A trainer's
    Pokémon that was replaced after it fainted (0 HP in ``first``, or its personality in ``fainted``: seen
    at 0 HP at some reading of the act) is told as fainted, not as having left (WP2.28: "Foe Goldeen left
    the battle and foe Seaking came out" after the Goldeen fainted, about 80 times in the Codex games)."""
    if first is None or last is None or first.battle is None or last.battle is None:
        return None
    parts = []
    by_key = {(x.side, x.battler): x for x in first.battle.battlers}
    for y in last.battle.battlers:
        x = by_key.get((y.side, y.battler))
        if x is None or x.absent:
            continue
        if y.absent:
            # WP2.26: in a double battle a Pokémon that fainted with no one to replace it leaves its place
            # absent (gAbsentBattlerFlags) and keeps its data, HP 0. Until then the result skipped it: the Sol
            # game's T1486 ("SPEAROW fainted!") and T1488 ("Foe RAPIDASH fainted!") named neither.
            if x.personality == y.personality and y.hp == 0 and x.hp != 0:
                parts.append(f"your {y.species} HP {x.hp}→0/{y.max_hp} (fainted)" if y.side == "player"
                             else f"foe {y.species} HP {x.hp_percent}%→0% (fainted)")
            continue
        if x.personality != y.personality:
            if y.side == "player":
                parts += _switched_hp(first, last, x, y)
            elif not foe_told:   # a trainer's next Pokémon (Dec 8, 2026: the result had said nothing, Codex Luna T190)
                if x.hp == 0:
                    parts.append(f"foe {x.species} had fainted, and foe {y.species} came out (HP {y.hp_percent}%)")
                elif x.personality in fainted:
                    parts.append(f"foe {x.species} HP {x.hp_percent}%→0% (fainted), and foe {y.species} came out "
                                 f"(HP {y.hp_percent}%)")
                else:
                    parts.append(f"foe {x.species} left the battle and foe {y.species} came out (HP {y.hp_percent}%)")
            continue
        if y.side == "player" and x.hp != y.hp:
            parts.append(f"your {y.species} HP {x.hp}→{y.hp}/{y.max_hp}" + (" (fainted)" if y.hp == 0 else ""))
        elif y.side == "opponent" and x.hp_percent != y.hp_percent:
            parts.append(f"foe {y.species} HP {x.hp_percent}%→{y.hp_percent}%" + (" (fainted)" if y.hp == 0 else ""))
    return ", ".join(parts) if parts else None


def _confusion_sentences(first: Facts | None, last: Facts | None) -> list[str]:
    """"Venusaur is no longer confused." for each of the player's Pokémon on the field at both battle readings
    that was confused at the first and is not at the last, at more than 0 HP (WP2.28: a Full Restore that
    cured both paralysis and confusion was told as "Venusaur's paralysis was cured." alone, Terra T3778).
    Confusion is a battle state (``status2``), not the party's status field, so ``_status_sentences`` cannot
    see it; it also ends by itself ("snapped out of confusion!"), which this tells the same way."""
    if first is None or last is None or first.battle is None or last.battle is None:
        return []
    from harness.gen3.party import is_confused
    was = {x.personality: x for x in first.battle.player if not x.absent}
    out = []
    for y in last.battle.player:
        x = was.get(y.personality)
        if x is not None and not y.absent and y.hp > 0 and is_confused(x) and not is_confused(y):
            out.append(f"{_display_name(y.species, y.nickname)} is no longer confused.")
    return out


def _switched_hp(first: Facts, last: Facts, out, came) -> list[str]:
    """HP phrases for a switch in one battler slot: the Pokémon called back (``out``, its battle HP in
    ``first`` against its party HP in ``last``) and the one sent out (``came``, its party HP in
    ``first`` against its battle HP in ``last``), each only when it changed."""
    parts = []
    gone = next((m for m in last.party if m.usable and m.personality == out.personality), None)
    if gone is not None and gone.hp != out.hp:
        parts.append(f"your {out.species} HP {out.hp}→{gone.hp}/{gone.max_hp}" + (" (fainted)" if gone.hp == 0 else ""))
    was = next((m for m in first.party if m.usable and m.personality == came.personality), None)
    if was is not None and was.hp != came.hp:
        parts.append(f"your {came.species} HP {was.hp}→{came.hp}/{came.max_hp}" + (" (fainted)" if came.hp == 0 else ""))
    return parts


def _merge(segs: list[_Seg]) -> list[_Seg]:
    out: list[_Seg] = []
    for s in segs:
        p = out[-1] if out else None
        if p is not None:
            if s.kind == p.kind == "move" and s.button == p.button and p.into is None:
                p.tiles += s.tiles
                p.count += 1
                p.ledge = p.ledge or s.ledge
                p.runs |= s.runs
                p.into = s.into
                continue
            if s.kind == "map" and p.kind == "move" and s.button == p.button and p.blocked_at is None:
                p.entered = True       # that press is spent too: it went through a door, stairs or a mat
            if s.kind == "blocked" and p.kind == "move" and s.button == p.button and p.blocked_at is None:
                p.blocked_at = s.blocked_at
                p.runs |= s.runs
                continue
            if s.kind == "blocked" and p.kind == "blocked" and s.button == p.button:
                p.count += 1
                p.turned = p.turned or s.turned
                continue
            if s.kind == p.kind and s.kind in ("advance", "nothing", "screen", "pressed"):
                p.count += 1
                p.buttons += s.buttons
                p.on_text = p.on_text and s.on_text
                continue
            if s.kind == p.kind == "no_letter":
                continue
            if s.kind == p.kind == "cursor" or s.kind == p.kind == "pocket" or s.kind == p.kind == "keyboard" or s.kind == p.kind == "value" and s.phrase.split(" is now")[0] == p.phrase.split(" is now")[0]:
                out[-1] = s
                continue
            if s.kind == p.kind == "name" and s.name_op == p.name_op and s.name_op in ("add", "delete") \
                    and p.cursor_to is None:
                p.chars = p.chars + s.chars if s.name_op == "add" else s.chars + p.chars
                p.tail, p.cursor_to = s.tail, s.cursor_to
                p.count += 1
                continue
        out.append(s)
    pushes: dict[int, int] = {}
    for s in out:
        if s.kind == "push":
            for run in s.runs:
                pushes[run] = pushes.get(run, 0) + 1
    for s in out:
        if s.kind == "move":
            s.spent = sum(pushes.get(run, 0) for run in s.runs)
    names = [s for s in out if s.kind == "name"]
    for s in names[:-1]:
        s.tail = ""          # the name as it is now is said once, after the last change to it
    return out


def _hopped(r: PressRecord) -> bool:
    """A press that went two tiles jumped a ledge: its player object went over a ledge tile
    (``PressRecord.ledge``), not over plain ground or water, as two steps on a bicycle or in the water did at
    the old hold (WP7.61: 44 "jumped down a ledge" in three games with no ledge). True when the press's tiles
    were not read."""
    return r.ledge is not False


def _moved_to_phrase(r: PressRecord) -> str:
    """A field direction press that ended neither one tile on nor over a ledge: where it ended, and, when the
    player was on a Cycling Road slope (``MB_CYCLING_ROAD_PULL_DOWN``) after it, that the slope did it."""
    sa = r.after.snapshot
    if getattr(r, "pad", None) is not None:
        (px, py), _ = r.pad
        return f"stepped onto ({px},{py}), which moved you to ({sa.x},{sa.y}) in this same place"     # WP7.64
    return f"moved to ({sa.x},{sa.y})"


_HOLD_ON = (Button.UP, Button.LEFT, Button.RIGHT)
"""Presses a slope press keeps its button held into (see "Riding the slope"; DOWN rolls, so it ends a run)."""


def _ride_roll(ride: SlopeRide) -> tuple[tuple[int, int], tuple[int, int]] | None:
    """``PressRecord.roll`` of a slope press: (reached, end) when the bike rolled on after the press."""
    return None if ride.kept or ride.end == ride.reached else (ride.reached, ride.end)


def _ride_phrase(r: PressRecord) -> str | None:
    """What a press on a Cycling Road slope did (WP7.63), or None when the plain words fit (a step that went its
    tile and stopped or kept the pad held; a press that went nowhere)."""
    ride = r.ride
    btn = r.button
    (sx, sy), (rx, ry), (ex, ey) = ride.start, ride.reached, ride.end
    rolled = (ex, ey) != (rx, ry)
    back = ", where you started" if (ex, ey) == (sx, sy) else ""
    if btn == Button.UP:
        if (rx, ry) == (sx, sy):
            return f"could not ride up from ({sx},{sy}), and the slope carried you down to ({ex},{ey})" if rolled \
                else None
        text = f"rode up the slope to ({rx},{ry})"
        if ride.stop == "level" and not rolled:
            return text + ", onto level ground"
        if ride.stop == "blocked":
            text += ", where the way up was blocked"
        if rolled:
            text += f", then the slope carried you down to ({ex},{ey}){back}"
        return text
    if btn == Button.DOWN:
        return f"rolled down the slope to ({ex},{ey})" if (ex, ey) != (sx, sy) and ey > sy + 1 else None
    if not rolled:
        return None
    word = _DIR_WORD[btn]
    if (rx, ry) == (sx, sy):
        return f"could not move {word} from ({sx},{sy}), and the slope carried you down to ({ex},{ey})"
    return f"moved {word} to ({rx},{ry}), then the slope carried you down to ({ex},{ey}){back}"


def _roll_phrase(r: PressRecord) -> str:
    """A press on the bicycle that a Cycling Road slope carried on (WP7.61): "moved up to (12,158), then the
    slope carried you down to (12,159), where you started"."""
    (rx, ry), (ex, ey) = r.roll
    sb = r.before.snapshot
    text = f"moved {_DIR_WORD[r.button]} to ({rx},{ry}), then the slope carried you down to ({ex},{ey})"
    if (ex, ey) == (sb.x, sb.y):
        text += ", where you started"
    return text


def _push_phrase(p: "BoulderPush") -> str:
    """What a push did (WP7.61): "pushed the boulder from (13,16) to (13,15)"."""
    if p.fell:
        return (f"pushed the boulder from ({p.start[0]},{p.start[1]}) onto the hole at ({p.to[0]},{p.to[1]}), "
                f"and it fell through")
    return f"pushed the boulder from ({p.start[0]},{p.start[1]}) to ({p.to[0]},{p.to[1]})"


@dataclass(frozen=True)
class BoulderPush:
    """A boulder a field direction press pushed with Strength (WP7.61; ``TryPushBoulder``, ``StartStrengthAnim``):
    the player stays, the boulder goes one tile the way of the press. ``fell``: it landed on a hole
    (``MB_FALL_WARP``) and fell through (``HandleBoulderFallThroughHole`` removes it)."""
    start: tuple[int, int]
    to: tuple[int, int]
    fell: bool = False

    def to_json(self) -> dict[str, Any]:
        return {"from": list(self.start), "to": list(self.to), "fell": self.fell}


@dataclass(frozen=True)
class SlideSeen:
    """What a field direction press did on a spinning floor (WP7.60), from the tiles the player object went
    over during the press and its settle (``Executor._probe_trail``)."""
    start: tuple[int, int]
    """Where the player stood before the press."""
    onto: tuple[int, int]
    """The first spinning arrow the press stepped onto."""
    end: tuple[int, int]
    """Where the player came to rest."""
    legs: tuple[str, ...]
    """The ways the slide went, in order, one word per change of way (``right``, ``down``)."""
    stop: bool
    """It ended on a stop tile (``MB_STOP_SPINNING``)."""
    before: int = 0
    """Tiles the press walked before the step onto the arrow (0: the press's one step was onto it)."""
    ice: bool = False
    """``onto`` is sliding ice, not a spinning arrow (WP7.78)."""
    fall: bool = False
    """``onto`` is a waterfall whose current carried the player down (WP7.78)."""

    def to_json(self) -> dict[str, Any]:
        return {"onto": list(self.onto), "end": list(self.end), "legs": list(self.legs), "stop": self.stop,
                **({"ice": True} if self.ice else {}), **({"fall": True} if self.fall else {})}


def slide_seen(trail: list[tuple[tuple[int, int], int]], spins: dict[int, str],
               ice: dict[int, str] | None = None, waterfall: int | None = None) -> SlideSeen | None:
    """The slide a press made, from its trail ((tile, behaviour) each time the player object's tile changed,
    the tile before the press first): None unless a tile after the first is a spinning arrow, or sliding ice that
    carried the player on (``ice``: behaviour -> ``tilemap.ICE``...; WP7.78)."""
    tiles = [t for t, _ in trail]
    first = next((i for i in range(1, len(trail)) if spins.get(trail[i][1]) in _BUTTON_OF), None)
    icy = False
    if first is None and ice:
        first = next((i for i in range(1, len(trail) - 1) if ice.get(trail[i][1]) == ICE), None)
        icy = True
    fall = False
    if first is None and waterfall is not None and tiles[-1] != tiles[0]:
        first = next((i for i in range(1, len(trail) - 1) if trail[i][1] == waterfall), None)
        icy, fall = False, first is not None
    if first is None:
        return None
    legs: list[str] = []
    for a, b in zip(tiles[first:], tiles[first + 1:]):
        word = _step_word(b[0] - a[0], b[1] - a[1])
        if not legs or legs[-1] != word:
            legs.append(word)
    return SlideSeen(tiles[0], tiles[first], tiles[-1], tuple(legs), spins.get(trail[-1][1]) == SPIN_STOP,
                     first - 1, icy, fall)


def _fell_words(fell: tuple[str, tuple[int, int]]) -> str:
    """"the ice at (8,3) broke and you fell into" (WP7.78, item 69: the fall had read "entered Icefall Cave - B1F", and
    Terra never learned that it was the ice)."""
    what, (x, y) = fell
    return f"the ice at ({x},{y}) broke and you fell into" if what == "ice" else \
        f"you fell through the hole at ({x},{y}) into"


def _slide_phrase(sl: SlideSeen, button: Button) -> str:
    """"stepped onto the spinning arrow at (7,14) and slid right to (9,14), a stop tile" (WP7.60: the result had
    said "moved to (9,14)", or "could not move" when the slide brought the player back to where they stood)."""
    x, y = sl.onto
    lead = ""
    if sl.before:
        lead = f"moved {sl.before} step{'s' if sl.before > 1 else ''} {_DIR_WORD[button]}, then "
    text = f"{lead}stepped onto the {'ice' if sl.ice else 'spinning arrow'} at ({x},{y})"
    if not sl.legs:
        return text + ", which could not push you on: something is in the way"
    ex, ey = sl.end
    if sl.fall:
        return f"{lead}moved onto the waterfall at ({x},{y}) and its current carried you down to ({ex},{ey})"
    text += " and slid " + ", then ".join(sl.legs) + f" to ({ex},{ey})"
    if sl.end == sl.start:
        text += ", where you started"
    if sl.stop:
        text += ", a stop tile"
    return text


def _from_into(at: tuple[int, int], button: Button) -> str:
    """"from (42,36) into (42,37)": the tile a blocked press left the player on and the one it tried to
    enter. Before WP7.39 the result said "blocked at (42,36)", the player's own tile, and a 12B wrote
    memory entries naming the tiles it stood on as walls (T1344)."""
    dx, dy = DIRECTIONS[button]
    return f"from ({at[0]},{at[1]}) into ({at[0] + dx},{at[1] + dy})"


def _phrase(s: _Seg, requested: dict[int, Press]) -> str:
    if s.kind == "move":
        d = _DIR_WORD[s.button]
        wanted = sum(requested[i].count for i in s.runs if i in requested and requested[i].button == s.button)
        steps = s.count
        used = steps + (1 if s.entered else 0)
        noun = "step" if steps == 1 else "steps"
        # a run that pushed a boulder (WP7.61) is told press by press, so no "of N" is said of its moves
        text = f"moved {steps} {noun} {d}" if used >= wanted or s.spent else f"moved {steps} of {wanted} steps {d}"
        if s.ledge:
            text += " (jumped down a ledge)"
        if s.into is not None:
            text += f", crossing into {s.into}"
        if s.blocked_at is not None:
            text += ", then could not move " + _from_into(s.blocked_at, s.button)
        return text
    if s.kind == "blocked":
        d = _DIR_WORD[s.button]
        if s.turned:
            return f"turned {d} but could not move " + _from_into(s.blocked_at, s.button)
        return f"could not move {d} " + _from_into(s.blocked_at, s.button)
    if s.kind == "advance":
        return "advanced the text" if s.count == 1 else f"advanced the text {_times(s.count)}"
    if s.kind == "nothing":
        if s.on_text:      # WP2.28: Sol T2764, T2825 had read "nothing changed after LEFT x2, UP x2"
            return f"{_press_list(s.buttons)} did nothing, because a text box was still on the screen"
        return "nothing changed" if s.count == 1 else f"nothing changed after {_press_list(s.buttons)}"
    if s.kind == "screen":
        return "the screen changed"
    if s.kind == "pressed":
        return f"little visible change after {_press_list(s.buttons)}"
    if s.kind == "name":
        return _name_phrase(s)
    return s.phrase


_AUTO_ENDINGS = {
    "free": "you can move again",
    "question": "now a question is waiting",
    "screen": "then the screen changed",
    "quiet": "now a screen the harness cannot read is open",
    "cap": "the game is still busy",
    "limit": "the text is still going",
    "sign_again": "the same text is open again: each time it closes, the slope rolls you into the sign once more",
    "braille": "now a text written in Braille is on the screen",
    "unread": "now a message the harness cannot read is waiting",
    "unreadable": "then the screen changed",
    "hall_of_fame": "now the Hall of Fame is shown",          # WP7.88
    "credits": "now the end credits are shown",
}


def _auto_ending(ended: str, ways: list[str] | None) -> str:
    """Why auto-advance stopped, in words (``_AUTO_ENDINGS``); for a sign the slope rolls the player into, with the
    presses that lead off it (``Executor._slope_ways``, WP7.82)."""
    text = _AUTO_ENDINGS.get(ended, "then it stopped")
    if ended == "sign_again" and ways:
        text += f" ({' or '.join(ways)} closes it and takes you off that lane)"
    return text


def _auto_sentence(auto_records: list[PressRecord], auto: dict[str, Any]) -> str:
    """One sentence for the presses auto-advance made, or '' when it made none."""
    if not auto_records:
        return ""
    # The boxes counted are the texts listed for the model (``seen_text``), so that the count and
    # the list agree: a box that scrolled is one box, and boxes it passed that the model's own
    # presses had opened are in the list too.
    n = auto.get("listed", len(auto_records))
    text = "The text was advanced for you" + (f" ({n} {'box' if n == 1 else 'boxes'})" if n else "")
    events = _auto_events(auto_records)
    if events:
        text += "; along the way " + "; ".join(events)
    ended = auto["ended"]
    if ended == "menu":
        ending = f"now {_PLACE_WORDS.get(auto['detail'], 'a menu')} is open"
    else:
        ending = _auto_ending(ended, auto.get("ways"))
    return f"{text}, and {ending}."


def _auto_events(auto_records: list[PressRecord]) -> list[str]:
    """Battles starting or ending, places entered and scenes passed during auto presses, in order."""
    events = []
    for r in auto_records:
        b, a = r.before, r.after
        if a.mode == BATTLE and b.mode != BATTLE and not _battle_on(b):
            events.append(_battle_start_words(a))
        if b.mode == BATTLE and a.mode != BATTLE:
            events.append(_battle_end_words(b, a, r.passed))
        if b.mode == BATTLE and a.mode == BATTLE and _new_battle(b, a):
            events.append("that battle ended, and another" + _battle_start_words(a).removeprefix("a"))
        if (b.snapshot.map_group, b.snapshot.map_num) != (a.snapshot.map_group, a.snapshot.map_num):
            events.append(f"entered {getattr(a, 'place', a.location)}")
        passed = _passed_words(r)
        if passed:
            events.append(passed)
    return events


def _paged_phrase(p: PagedRun) -> str:
    """What text paged before an item did, as one phrase of the feedback line (WP7.49): "the text was
    advanced for you (4 boxes) and the battle ended: you won", then the screen it stopped at unless the
    player is free (the item after it says what came of that): "and now a question is waiting"."""
    n = p.boxes
    text = "the text was advanced for you" + (f" ({n} {'box' if n == 1 else 'boxes'})" if n else "")
    events = _auto_events(p.records)
    if p.ended == "menu":
        events.append(f"now {_PLACE_WORDS.get(p.detail, 'a menu')} is open")
    elif p.ended != "free":
        events.append(_auto_ending(p.ended, p.ways))
    return text + (" and " + " and ".join(events) if events else "")


def _step_word(dx: int, dy: int) -> str:
    """The direction of a step (dx, dy) on the map: up, down, left or right (y grows downward)."""
    if abs(dy) >= abs(dx):
        return "up" if dy < 0 else "down"
    return "left" if dx < 0 else "right"


def _walk_then(w: WalkRun) -> str:
    """", then <what ended the walk>" for a walk ended by an event, else ''. A step of the walk that
    left the player facing a sign the game opens at the end of a step (``TrySetUpWalkIntoSignpostScript``,
    facing north or south) is said as such: the walk did not walk into the sign, it passed it (T2150:
    "then walked into the sign at (39,59) and read it" for a walk heading left past it)."""
    if w.event is None or not w.records:
        return ""
    r = w.records[-1]
    sb, sa = r.before.snapshot, r.after.snapshot
    if r.sign is not None and (sb.x, sb.y) != (sa.x, sa.y):
        # "a step left you facing" read as a step to the left (WP7.42, T626: it was a step up)
        way = _step_word(sa.x - sb.x, sa.y - sb.y)
        return (f", then a step {way} brought you face to face with the sign at ({r.sign[0]},{r.sign[1]}), "
                "and the game opened it")
    return ", then " + (_event(r).phrase or "the screen changed")


def _cut_short_sentence(walks: list[WalkRun], auto_records: list[PressRecord], end: Facts,
                        random_wild: Callable[[], bool] = lambda: True) -> str | None:
    """For an act whose last walk (a ``walk_to`` or a go_to inside one place) was stopped on the way by
    a battle, or by a trainer who saw the player: that the same item sent again goes on (WP7.42). In the
    Qwen3.8 Flash game of Dec 3, 2026, 21 walks in turns 779 to 1167 were cut by wild battles, and the
    walks to the unused stairs (19,14) of Mt. Moon 1F were sent again 1 time in 5 and never finished;
    a go_to's feedback said "send the same go_to again" only after an exit. A walk stopped by a message
    of the map's own (a scripted stop) gets no such sentence: sent again it would stop there again.
    WP7.75: nor does a walk cut by a trainer or a scripted battle, only by a random wild encounter
    (``random_wild``, read from RAM): Luna was told to send the same walk_to again 889 times at the Pokémon
    Tower 6F ghost, whose coord event starts the battle on every step onto (11,15)."""
    w = walks[-1] if walks else None
    if w is None or type(w) not in (WalkRun, GoRun) or w.ended != "stopped" or not w.records \
            or w.event not in (MODE_CHANGED, DIALOG_CHANGED) or _on_target(w):
        return None
    if isinstance(w, GoRun) and w.entered is not None:
        return None
    last = w.records[-1]
    battle = (last.after.mode == BATTLE or end.mode == BATTLE or PASSED_TRAINER in last.passed
              or last.after.mode_state.detail == "trainer_approach"
              or any(r.after.mode == BATTLE for r in auto_records))
    if not battle or PASSED_TRAINER in last.passed or last.after.mode_state.detail == "trainer_approach" \
            or not random_wild():
        return None
    item = "go_to" if isinstance(w, GoRun) else "walk_to"
    return f"The walk was cut short by a battle: once it is over, send the same {item} again to go on."


def _on_target(w: WalkRun) -> bool:
    """A walk_to stopped by a battle or a dialog with the player on the tile it was sent to (WP7.95, item 173): a walk
    to an exit mat whose last step started a battle, before the press through it. It is told as a walk to its tile, and
    no cut-short sentence asks for it again (Qwen 4 T19344: "Walked 6 steps toward (11,20), then a battle started ...
    The walk was cut short by a battle", with the player on the mat at (11,20))."""
    return (type(w) in (WalkRun, ExploreRun) and w.ended == "stopped" and w.steps > 0 and w.end is not None
            and tuple(w.end) == tuple(w.target) and w.event in (MODE_CHANGED, DIALOG_CHANGED))


def _walk_phrase(w: WalkRun) -> str:
    """What one walk did, in the words of "Walking" (module docstring)."""
    if isinstance(w, GoRun):
        return _go_phrase(w)
    if isinstance(w, DetourRun):
        return _detour_phrase(w)
    if isinstance(w, ExploreRun):
        return _explore_phrase(w)
    return _plain_walk_phrase(w)


def _test_phrase(ct: ClaimTestRun) -> str:
    """What one claim's test did (see "Testing a claim"): each exit gone through, then the last walk."""
    if ct.ended == "unavailable":
        return "test pressed nothing: no test is offered on this turn"
    if ct.ended == "again":
        return "test pressed nothing: it walks only once, and it already did in this action"
    if ct.ended == "not_free":
        return f"could not test because {ct.reason}"
    head = f"walked toward {ct.thing()} to test your claim: "
    parts = []
    for leg in ct.legs:
        n = leg.steps
        walked = f"walked {n} step{'s' if n != 1 else ''} and " if n else ""
        if leg.exit_label is not None and leg.entered is not None:
            parts.append(f"{walked}went through the {leg.exit_label.split(', press')[0]} into {leg.entered}")
        elif leg.exit_label is not None:
            of = f"{n} of {leg.planned} steps" if leg.planned > n else f"{n} step{'s' if n != 1 else ''}"
            parts.append(f"walked {of} toward the {leg.exit_label.split(', press')[0]}" + _walk_then(leg)
                         if leg.ended in ("stopped", "blocked", "moved_off") and n else _plain_walk_phrase(leg))
        else:
            parts.append(_plain_walk_phrase(leg))
    if ct.ended == "seen":
        new = (ct.seen_after or 0) > ct.baseline
        parts.append("it is on screen from here" if parts
                     else "it came on screen during an earlier walk of this test, so nothing was walked" if new
                     else "it had already been examined, so nothing was walked")
    elif ct.ended == "no_way" and not ct.legs:
        parts.append("no way to it was found from here, so nothing was pressed")
    elif ct.ended == "no_way" and ct.legs and ct.legs[-1].entered:
        parts.append("no way on was found from there")
    elif ct.ended == "exits":
        parts.append(f"a test goes through at most {MAX_TEST_EXITS} exits")
    elif ct.ended == "stopped" and ct.legs and ct.legs[-1].entered:
        parts.append("the game took over there")
    return head + ", then ".join(parts)


def _explore_phrase(w: ExploreRun) -> str:
    """What one explore did, in the words of "Exploring" (module docstring): the target in the words of
    its line, then the walk as a walk_to's phrase says it, and the press through an exit."""
    if w.ended == "unavailable":
        if w.again:
            return "explore pressed nothing: it walks only once, and it already did in this action"
        return "explore pressed nothing: it is not offered on this turn"
    if w.ended == "not_free":
        return f"could not explore because {w.reason}"
    if w.ended == "no_target":
        return "explore found nothing left to explore that can be walked to from here, so nothing was pressed"
    head = f'explored toward "{(w.target_text or "").strip().removesuffix(".")}": '
    if not w.through:        # no press through an exit was made: the walk says it all
        return head + _plain_walk_phrase(w)
    t = f"({w.target[0]},{w.target[1]})"
    key = w.press.upper()
    walked = w.walk_words
    if w.entered is not None:
        if w.edge:
            return head + (f"{walked}, then crossed into {w.entered}" if walked else f"crossed into {w.entered} from {t}")
        return head + (f"{walked}, then went through it into {w.entered}" if walked
                       else f"went through the exit at {t} into {w.entered}")
    if w.ended == "stopped":
        return head + (f"{walked}, then pressed {key}" if walked else f"pressed {key} at {t}") + _walk_then(w)
    if w.ended == "blocked":
        return head + (f"{walked}, then {key} did not take you through" if walked
                       else f"{key} at {t} did not take you through")
    end = f"({w.end[0]},{w.end[1]})" if w.end is not None else t
    return head + (f"{walked}, then {key} took you to {end}" if walked else f"{key} at {t} took you to {end}")


def _plain_walk_phrase(w: WalkRun) -> str:
    """What one walk to a tile did (a walk_to, or the walk of an explore)."""
    t = f"({w.target[0]},{w.target[1]})"
    n = w.steps
    steps = f"{n} step" if n == 1 else f"{n} steps"
    of = steps if n >= w.planned else f"{n} of {w.planned} steps"
    end = f"({w.end[0]},{w.end[1]})" if w.end is not None else t
    then = _walk_then(w)
    if w.ended == "not_free":
        return f"could not walk to {t} because {w.reason}"
    if w.ended == "off_map":
        if w.size is None:
            return f"{t} is not in this place"
        text = f"{t} is not in this place, which goes from (0,0) to ({w.size[0] - 1},{w.size[1] - 1})"
        return f"{text}. {w.elsewhere.removesuffix('.')}" if w.elsewhere else text
    if w.ended == "dark":
        return f"{t} has not been seen: it is dark here, and a walk goes only over ground you have seen"
    if w.ended == "no_way":
        if n == 0:
            if w.solid and w.why is not None and (w.why.gate or w.why.reason in ("people", "boulder")):
                # item 119: the way that is closed is one to a tile beside it (Luna T53674: "the boulder at (19,18)
                # closes the way" to (19,19), a wall no push would let her stand on). Item 175 (Qwen 4 T21181, coach
                # note): the wall comes first, so the boulder does not read as what keeps the tile itself out of reach.
                text = (f"{t} cannot be stood on, so a walk there would end beside it, and no way to a tile beside it "
                        f"was found from here" + _why_words(w.why, t))
            else:
                text = f"no way to {t} was found from here" + _why_words(w.why, t)
            if w.part:
                text += f". {t} is {w.part}"
            return f"{text}. {w.elsewhere.removesuffix('.')}" if w.elsewhere else text
        return f"walked {of} toward {t}, then no way on was found from {end}" + _why_words(w.why, t)
    if w.ended == "gone":
        return f"walked {steps} to {end}, next to {t}, but the one you walked to is no longer there"
    if w.ended == "arrived":
        if w.kind in ("beside", "across"):
            stand = f"({w.stand[0]},{w.stand[1]})"
            g = f"({w.aim[0]},{w.aim[1]})"
            where = f"next to {g}" if w.kind == "beside" else f"across the counter from {g}"
            if w.lost is not None:
                # WP7.76: they moved on before the walk could face them (Terra T15709: "next to (11,64) (the one you
                # walked to moved there from (13,64)), facing left; the one you walked to has moved on to (12,64)")
                had = f", where the one you walked to had moved from {t}" if w.moved is not None and w.moved != w.target \
                    else ""
                if had:
                    walks = " " + w.moves.replace("walks ", "walk ", 1).replace("wanders ", "wander ", 1) + " and" \
                        if w.moves else ""
                    gone = f"; they{walks} have moved on to ({w.lost[0]},{w.lost[1]})"
                else:
                    walks = f" {w.moves} and" if w.moves else ""
                    gone = f"; the one you walked to{walks} has moved on to ({w.lost[0]},{w.lost[1]})"
                face = "" if then else f", so you are not facing them (you face {w.facing})"
                lead = f"you are at {stand}" if n == 0 else f"walked {steps} to {stand}"
                return f"{lead}, {where}{had}{gone}{face}{then}"
            if w.moved is not None and w.moved != w.target:     # WP2.17: the person walked to moved, and the walk followed
                where += f" (the one you walked to moved there from {t})"
            facing = "" if then else f", facing {w.facing}"
            if n == 0:
                return f"you are at {stand}, {where}{facing}{then}"
            return f"walked {steps} to {stand}, {where}{facing}{then}"
        if w.kind == "warp" and w.warp and then.startswith(", then entered "):
            # WP2.17: a walk_to at a door goes through it, and says so as what it did, not as news
            into = then.removeprefix(", then entered ")
            if n == 0:
                return f"went through the {w.warp} at {t} into {into}"
            return f"walked {steps} to the {w.warp} at {t} and went through it into {into}"
        if w.pads and w.kind == "warp":
            return _pad_words(w, steps) + then
        if n == 0:
            if w.kind == "warp" and then:      # the only press went through it: no step was walked
                return f"went through {t}{then}"
            what = f" ({w.underfoot})" if w.underfoot else ""
            return f"you are already at {t}{_in_place(w)}{what}{then}"
        return f"walked {steps} to {t}{then}"
    if w.ended == "stopped":
        if n == 0:
            return f"started to walk toward {t}{then}"
        if _on_target(w):
            return f"walked {steps} to {t}{then}"         # item 173
        return f"walked {of} toward {t}{then}"
    if w.ended == "blocked":
        return _walk_blocked(f"toward {t}", n, of, end)
    if w.ended == "cap":
        return f"walked {of} toward {t}; one walk goes at most {w.max_steps} steps"
    if w.ended == "surf":
        return _surf_words(w, f"to {t}", steps)
    return f"walked {steps} toward {t} and ended at {end}, facing {w.facing}"     # moved_off


def _walk_blocked(toward: str, n: int, of: str, end: str) -> str:
    """A walk that stopped because the way on stayed blocked: ``end`` is where the player stopped, not
    what blocked it (WP7.39; before, "blocked at (x,y)" named the player's own tile)."""
    if n == 0:
        return f"could not walk {toward}: the way on from {end}, where you are, was blocked"
    return f"walked {of} {toward}, then the way on from {end}, where you stopped, was blocked"


def _in_place(w: WalkRun) -> str:
    """" in <place>" for a walk that began in a known place (WP7.21: a coordinate written in another
    place is visibly about this one: "You are already at (4,7) in Pallet Town - your house 1F.")."""
    return f" in {w.place}" if w.place else ""


def _one_blocker(what: tuple[str, str], tile: tuple[int, int], memory: "Explorer | None", terrain,
                 moves: str | None = None, push: str | None = None) -> str:
    """The one whose absence alone opens a way (``pathfind.NoWay.near``), as the end of a "no way" sentence
    (WP7.67): "a small tree at (19,24) is in the way; you checked it, and it showed "This tree looks like it can be
    CUT down!"", with the memory's quote only when the player checked it and nothing else said. ``moves``: one who
    walks about (WP7.76): "a person (fighter) who walks left and right at (14,64) is in the way now". ``push``: what
    Strength, in use, does with a boulder (``_push_clause``), said in place of the quote (WP7.77)."""
    noun = re.sub(r" (?:is|stands) on \(-?\d+,-?\d+\)(?: now)?$", "", on_tile_words(what, tile, moves))
    out = f"{noun} at ({tile[0]},{tile[1]}) is in the way" + (" now" if moves else "")
    if push:
        return f"{out}; {push}"
    g, n = getattr(terrain, "map_id", (None, None))
    checked = memory.checked_words(f"{g}.{n}", tile) if memory is not None and g is not None else None
    return f"{out}; {checked}" if checked else out


MOVER_WAIT_FRAMES = 600
"""At most this many frames (10 s of play) a walk waits for people who walk about to step off its only way (item 135)."""
MOVER_WAIT_LOOK = 8
"""The way is looked for again every so many of those frames."""
MAX_TOGETHER = 4
"""``Executor._why_together`` names at most this many of those that close a way together."""


def _push_clause(push: tuple[tuple[int, int], str] | None, start: tuple[int, int]) -> str | None:
    """``Strength is in use: standing at (11,17), RIGHT pushes it`` for a boulder in the way that a run of pushes moves
    off it (``pathfind.NoWay.pushes``: the first push, possible now; WP7.77). At T46695 and T46707 Luna had the boulder
    on (12,17), was told only "a boulder at (12,17) is in the way; you checked it, and it showed "It's a big
    boulder..."", and left the cave both times, which put the boulder back.
    Since item 150 it says that a walk leads to that tile (``push_clears`` planned one): told (11,17) at T58549, Luna went
    round by the exit mat (11,20), which put the boulder back for the 189th time, though the tile was 3 steps away."""
    if push is None:
        return None
    (x, y), d = push
    where = "from where you stand" if (x, y) == tuple(start) else \
        f"standing at ({x},{y}), which a walk_to reaches from here"
    return f"Strength is in use: {where}, {d.upper()} pushes it"


def boulder_words(tiles) -> str:
    """``the boulder at (4,12) closes the way, and no run of up to 4 pushes from where you can walk opens it``
    (WP7.73, ``NoWay`` reason ``boulder``): said of boulders no Strength push moves off the way
    (``pathfind.push_clears``), in place of "is in the way", which the model had taken for a way past them.
    Since WP7.76 it says what the search tried (``PUSH_DEPTH`` pushes in a row, from tiles a walk reaches) and
    no more: it had read "pushing it cannot clear it", and on Luna's T39302 the next turns pushed that boulder
    twice and walked through (the search had taken the boulder's level for the player's)."""
    from harness.gen3.pathfind import PUSH_DEPTH
    tiles = [t for t in tiles if t is not None]
    tried = f"no run of up to {PUSH_DEPTH} pushes from where you can walk opens it"
    if len(tiles) == 1:
        return f"the boulder at ({tiles[0][0]},{tiles[0][1]}) closes the way, and {tried}"
    names = [f"({x},{y})" for x, y in tiles]
    return f"the boulders at {', '.join(names[:-1])} and {names[-1]} close the way, and {tried}"


def _across_counter(terrain, start, elevation, target) -> "pathfind.NoWay | None":
    """When someone stands on ``target`` behind a counter: ``NoWay("counter", stand, blockers=(counter,))``, the counter
    tile beside the target and the tile across it a walk reaches (WP7.74: walk_to the Indigo Plateau clerk's (0,7)
    read "that tile can be stood on, but nothing on this map connects it to where you are", Terra T8743, T11494,
    T12573). None otherwise."""
    if not any(b.current == tuple(target) for b in tuple(terrain.bodies) + tuple(getattr(terrain, "soft", ()))):
        return None          # someone on the screen, or a person off it at their template tile
    tx, ty = target
    found = []
    for dx, dy in DIRECTIONS.values():
        c = (tx + dx, ty + dy)
        stand = (tx + 2 * dx, ty + 2 * dy)
        if not (terrain.inside(*c) and terrain.inside(*stand)):
            continue
        if terrain.tile(c[0], c[1], elevation)[0] != COUNTER:
            continue
        if stand == tuple(start):
            found.append((0, stand, c))
            continue
        route = pathfind.plan(terrain, start, elevation, stand)
        # the walk must end on that tile itself (review #11: someone standing there makes it a walk beside it)
        if route is not None and route.kind == "arrive" and tuple(route.stand) == stand:
            found.append((len(route.steps), stand, c))
    if not found:
        return None
    _, stand, c = min(found)                # the nearest side to talk from
    return pathfind.NoWay("counter", stand, blockers=(c,))


def _ahead(tile: tuple[int, int], direction: str) -> tuple[int, int]:
    dx, dy = DIRECTIONS[Button(direction.upper())]
    return tile[0] + dx, tile[1] + dy


def _why_words(why: "pathfind.NoWay | None", tile: str | None) -> str:
    """Why no way was found, as the end of a sentence (``pathfind.why_no_way``); ``tile`` is the
    target's coordinates for a walk_to, None for the exit of a go_to."""
    if why is None:
        return ""
    if getattr(why, "gate", ()):
        from harness.gen3.ground import tiles_text
        rest = _why_words(_replace(why, gate=()), tile)
        rest = f"; another way is closed too:{rest[1:]}" if rest.startswith(":") and why.reason != "closed_off" else ""
        verb = "closes" if len(why.gate) == 1 else "close"
        return f": {tiles_text(list(why.gate), 'blocked')} and {verb} the way (the ground there changed){rest}"
    if why.reason == "people":
        if why.near and why.on_target and tile is not None:
            return f": {tile} itself was not free: someone was stepping off it to ({why.near[0]},{why.near[1]})"
        if len(why.blockers) > 1:
            # WP7.66: every one whose absence alone opens the way, a tree or a rock first
            things = why.words or tuple(f"something stands on ({x},{y})" for x, y in why.blockers)
            return ": the way opens if any one of these is gone: " + "; ".join(things)
        if why.near and why.words:          # WP7.67: one, named
            return f": {why.words[0]}"
        if why.near:
            return f": what stands at ({why.near[0]},{why.near[1]}) is in the way"
        if why.together and why.words:      # WP7.80: no one of them alone, all of them together
            return ": the way opens when all of these are gone: " + "; ".join(why.words)
        return ": someone or something standing on the way blocks it"
    if why.reason == "boulder":
        return ": " + boulder_words(why.blockers or (why.near,))
    if why.reason == "counter" and why.near and why.blockers:
        (cx, cy), (sx, sy) = why.blockers[0], why.near
        return (f": someone stands there behind the counter at ({cx},{cy}); walk to ({sx},{sy}), face the counter "
                "and talk across it")
    if why.reason == "ice":            # WP7.78
        return f": the only way found goes over the cracked ice at ({why.near[0]},{why.near[1]}), and a walk does not step on it"
    if why.reason == "waterfall":
        return f": a waterfall at ({why.near[0]},{why.near[1]}) is in the way" + (f". {why.words[0]}" if why.words else "")
    if why.reason == "past_mat":
        return f": {why.words[0]}"
    if why.reason == "exit_blocked":
        return ": it is blocked now, so it cannot be used as it is"
    if why.reason == "closed_off":
        what = "that tile can be stood on, but " if tile is not None else ""
        if why.dark:         # WP7.62: the walks keep to the ground seen in the dark
            return f": {what}no ground you have seen connects it to where you are"
        return f": {what}nothing on this map connects it to where you are"
    near = f"; the nearest tile that can be reached is ({why.near[0]},{why.near[1]})" if why.near else ""
    what = "that tile is a spinning arrow, which cannot be stood on" if why.arrow else \
        "that tile is on the slope, where the bicycle rolls down and cannot stop" if getattr(why, "slope", False) \
        else "that tile cannot be stood on"
    over = " over ground you have seen" if why.dark else ""
    return f": {what}, and no tile next to it can be reached from here{over}{near}"


def _detour_phrase(w: "DetourRun") -> str:
    """What a way around a blocked run did (see "Walking around")."""
    t = f"({w.target[0]},{w.target[1]})"
    n = w.steps
    steps = f"{n} step" if n == 1 else f"{n} steps"
    of = steps if n >= w.planned else f"{n} of {w.planned} steps"
    end = f"({w.end[0]},{w.end[1]})" if w.end is not None else t
    head = "its text was closed and you were walked around the sign" if w.sign is not None \
        else "you were walked around it"
    if n == 0 and w.ended in ("blocked", "no_way"):
        # WP7.69: no step was taken, so nobody was walked around anything ("you were walked around it toward
        # (11,10): 0 of 3 steps" on Route 21, Luna T19401)
        tried = "its text was closed and a way around the sign" if w.sign is not None else "a way around it"
        if w.ended == "blocked":
            return f"{tried} toward {t} was tried, but its first step was blocked too, so you are still at {end}"
        return f"{tried} toward {t} was tried, but no step of it could be taken from {end}"
    if w.ended == "arrived":
        if w.kind == "beside" and w.stand is not None and w.stand != w.target:
            # someone stepped onto the tile while walking: the walk ended next to it, not on it
            found = getattr(w, "end_object", None)
            what = on_tile_words(found, w.target).removesuffix(f" on {t}")
            if found is None or found[1] != "thing":
                what = what.replace(" stands", " now stands")
            return f"{head} to ({w.stand[0]},{w.stand[1]}) in {steps}, next to {t}, where {what}"
        return f"{head} to {t} in {steps}"
    then = _walk_then(w)
    if w.ended == "stopped":
        return f"{head} toward {t}: {of}{then}"
    if w.ended == "blocked":
        return f"{head} toward {t}: {of}, then the way on from {end}, where you stopped, was blocked"
    if w.ended == "cap":
        return f"{head} toward {t}: {of}, then the way round grew longer than {w.max_steps} steps"
    return f"{head} toward {t}: {of}, then no way on was found from {end}" + (f": {w.mover}" if w.mover else "")


#: Refusals of a way around that the feedback tells (WP7.11). The others are not news: the run's
#: last press was blocked (pressing into something on purpose), the player was not free or had left
#: the map, or already stood there.
TOLD_REFUSALS = ("end_not_standable", "leaves_map", "no_way", "cap", "dark")

_EXIT_WORDS = {"D": "a door", "E": "stairs or an entrance", "X": "an exit mat or side stairs"}


def _edge_to_cross(terrain: "pathfind.Terrain", origin: tuple[int, int], at: tuple[int, int], level: int,
                   directions: list[str]) -> tuple[int, int, str] | None:
    """For a run of presses that would have left the map (``leaves_map``): the nearest tile of the edge it aimed
    past that a walk from ``at`` reaches and from which a step over that edge goes on into the place connected there
    (``Terrain.connects``, ``crosses``), with the side; None when no other place connects there or no walk reaches
    such a tile (the app's first game, item 6: told 6 times that a run would have left the place, 4 of them on
    Route 1, whose south edge at x=12..13 leads to Pallet Town)."""
    x, y = origin
    side = None
    for word in directions:
        dx, dy = pathfind.DIRECTIONS[word]
        if not terrain.inside(x + dx, y + dy):
            side = word
            break
        x, y = x + dx, y + dy
    if side is None or not terrain.connects(side):
        return None
    if side in ("up", "down"):
        row = 0 if side == "up" else terrain.height - 1
        tiles = [(c, row) for c in range(terrain.width)]
    else:
        col = 0 if side == "left" else terrain.width - 1
        tiles = [(col, r) for r in range(terrain.height)]
    ways = pathfind.Distances(terrain, at, level)
    way = ways.edge_way(tiles, side)
    if way is None or way.steps == 0 or not any(terrain.crosses(way.stand, side, e)
                                                for _, e in ways.tiles.get(way.stand, ())):
        return None
    return way.stand[0], way.stand[1], side


def _refusal_sentence(d: "DetourRun") -> str | None:
    """One sentence saying that a blocked run was not walked around and why (``walk_around`` on;
    see "Walking around"), or None for a refusal that is not news (``TOLD_REFUSALS``). Before
    WP7.11 a refusal was silent while the prompt promised a walk around "if you can stand there":
    14 refusals for ``end_not_standable`` against 7 detours walked in turns 1951 to 2150, and the
    model sent the same overshoot three times (T2040 to 2044)."""
    if d.refusal not in TOLD_REFUSALS:
        return None
    head = "You were not walked around the sign: " if d.sign is not None else "You were not walked around it: "
    # "had nothing been in the way" (WP7.39): the tile is where the whole run would have ended, which
    # read as where the presses did end when the first one was blocked (T1358, 35 times in T1330-1772).
    ended = "where these presses would have ended had nothing been in the way"
    if d.refusal == "leaves_map":
        out = head + ("had nothing been in the way, these presses would have ended past the edge of this place, "
                      "and a way around stays in it")
        if d.edge is not None:
            x, y, side = d.edge
            out += f'; {{"walk_to": [{x}, {y}]}} walks to the edge, then press {side.upper()} to cross it'
        return out + "."
    t = f"({d.target[0]},{d.target[1]})"
    if d.refusal == "dark":
        return head + (f"{t}, {ended}, has not been seen: it is dark here, and a way around goes only over ground "
                       "you have seen.")
    if d.refusal == "end_not_standable":
        if d.end_class == "P":
            return head + f"{on_tile_words(d.end_object, d.target)}, {ended}."
        if d.end_class in _EXIT_WORDS:
            return head + (f"{t}, {ended}, is {_EXIT_WORDS[d.end_class]}, "
                           f"and a way around never goes through one.")
        return head + f"{t}, {ended}, cannot be stood on."
    if d.refusal == "no_way":
        if d.mover:            # WP7.76: someone walking about closes it now, not a ledge (Terra T16155)
            return head + f"the way around to {t}, {ended}, is closed now: {d.mover}."
        if d.over_ledge:
            return head + (f"the only way to {t}, {ended}, jumps a ledge these presses "
                           f"would not have jumped.")
        return head + f"no way to {t}, {ended}, was found from here."
    # A way was found, only too long to walk for these presses: walk_to (the pathfinder, which
    # walk_around needs) goes there when sent (WP7.23; in the Qwen 3.6 run of Nov 30, 2026 the model
    # pressed into the same fence for 8 more turns after this sentence before it sent one).
    return head + (f"the way around to {t} is {d.way} steps, too long for these presses (at most {d.cap}); "
                   f'{{"walk_to": [{d.target[0]}, {d.target[1]}]}} walks it.')


def _over_stop_sentences(walks: list[WalkRun]) -> list[str]:
    """One sentence per stop that a walk of the act went over because no way around it was found
    (see "Stops and people off the screen"); only for walks that pressed something."""
    out, said = [], set()
    for w in walks:
        if w.over_stop is None or not w.records or w.over_stop in said:
            continue
        said.add(w.over_stop)
        x, y = w.over_stop
        out.append(f"The only way found crosses ({x},{y}), where you were stopped before "
                   f"{w.over_stop_words or 'by a message'}.")
    return out


def _slide_sentences(walks: list[WalkRun]) -> list[str]:
    """The spinning arrows the act's walks were slid along by, in one sentence (WP7.60): "On the way the
    spinning arrows at (9,10) and (10,14) slid you along." (each was one press of the walk)."""
    tiles: list[tuple[int, int]] = []
    for w in walks:
        for sl in w.slides:
            if sl.onto not in tiles and not sl.ice and not sl.fall:
                tiles.append(sl.onto)
    icy = [f"from ({sl.start[0]},{sl.start[1]}) to ({sl.end[0]},{sl.end[1]})" for w in walks for sl in w.slides if sl.ice]
    out = [f"On the way the ice carried you {", then ".join(icy)}."] if icy else []       # WP7.78
    out += [f"On the way you went down the waterfall at ({sl.onto[0]},{sl.onto[1]}) to ({sl.end[0]},{sl.end[1]})."
            for w in walks for sl in w.slides if sl.fall]
    if not tiles:
        return out
    names = [f"({x},{y})" for x, y in tiles]
    if len(names) == 1:
        return out + [f"On the way the spinning arrow at {names[0]} slid you along."]
    return out + [f"On the way the spinning arrows at {', '.join(names[:-1])} and {names[-1]} slid you along."]


SLOPE_HELD_SENTENCE = ("On the slope those presses were made one after another without letting go of the pad, "
                       "so the bicycle rolled only where it was let go.")
SLOPE_WALK_SENTENCE = ("The walk rode the slope: it held each direction until the bicycle got there and let go only "
                       "where the bicycle could stop.")


def _slope_sentences(records: list[PressRecord], walks: list[WalkRun]) -> list[str]:
    """What a run of held presses on a Cycling Road slope means (WP7.63): said once when one of the model's presses
    kept the pad held into the next, and once when a walk rode the slope."""
    out = []
    if any(r.ride is not None and r.ride.kept for r in records if r.walk is None and not r.auto):
        out.append(SLOPE_HELD_SENTENCE)
    last = records[-1] if records else None
    if last is not None and last.ride is not None and last.stop == MAP_CHANGED and last.ride.entered is not None \
            and last.ride.entered != last.ride.end:
        # "crossing into Route 17" names the place; where the slope there carried the bike is said here
        out.append(f"There the slope carried you down to ({last.ride.end[0]},{last.ride.end[1]}).")
    if any(w.rides for w in walks):
        out.append(SLOPE_WALK_SENTENCE)
    return out


def _ledge_sentences(walks: list[WalkRun], here: str | None = None) -> list[str]:
    """What the act's walks jumped, one sentence per direction (WP7.34: a walk_to on Route 1 jumped the ledge
    at (19,20) and said only where it ended; a ledge is one way, so the model is told). A walk that ended in another
    place names the ledges' own (``WalkRun.ledge_place``; WP7.78, item 35: T16953 entered Route 5 and gave (20,36), a
    ledge of Cerulean City)."""
    by_dir: dict[tuple[str, str], list[tuple[int, int]]] = {}
    for w in walks:
        place = getattr(w, "ledge_place", None)
        place = f" in {place}" if place and here and place != here else ""
        for x, y, d in w.ledges:
            if (x, y) not in by_dir.setdefault((d, place), []):
                by_dir[d, place].append((x, y))
    out = []
    for (d, place), tiles in by_dir.items():          # one sentence per direction, however many ledges
        over = "down" if d == "down" else f"{d} over"
        if len(tiles) == 1:
            x, y = tiles[0]
            out.append(f"On the way you jumped {over} the ledge at ({x},{y}){place}: it can only be jumped {d} from "
                       f"{_JUMP_FROM[d]}.")
        else:
            names = [f"({x},{y})" for x, y in tiles]
            listed = ", ".join(names[:-1]) + " and " + names[-1]
            out.append(f"On the way you jumped {over} the ledges at {listed}{place}: a ledge can only be jumped {d} from "
                       f"{_JUMP_FROM[d]}.")
    return out


def _or(words: list[str]) -> str:
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " or " + words[-1]


_CURSOR_WORDS = re.compile(r", cursor (?:is now )?on (?:[^,;(]|\([^)]*\))*")
"""", cursor on X" in a phrase; a part in brackets is X's own (the Fly map's "(column 7, row 6)", WP2.28)."""


def _choose_phrase(c: ChooseRun) -> str:
    """What one choose did (see "Choosing from a menu"): what was chosen and what came of it, in
    the words a press of A there gets, without where a cursor went (the menus are shown as lists)."""
    name = c.name
    if c.ended == "no_menu":
        return f'could not choose "{name}" because {c.reason}'
    if c.ended == "struggle":         # only when it named a move of its own (WP7.66)
        return f'"{name}" was not used: no move has PP left, so FIGHT used STRUGGLE'
    if c.ended == "encore":           # only when it named another move than the one Encore forced (WP7.36)
        return f'"{name}" was not used: under Encore only {c.encore} can be'
    if c.ended == "refused":
        if c.outcome == "ambiguous":
            return f'"{name}" could mean {_or(c.names)}; nothing was chosen. Send one of these'
        listed = ", ".join(c.names) if c.names else "none"
        out = f'"{name}" is not an entry of this menu, so nothing was chosen. The entries are: {listed}'
        if c.first is not None:
            what, entry = c.first
            noun = {"a move": "the move", "an item in your bag": "the item"}.get(what, "the Pokémon")
            out += (f'. {name} is {what}: choose {entry} first, then {noun}; both can be sent in one reply, as '
                    f'[{{"choose": "{entry}"}}, {{"choose": "{name}"}}]')
        return out
    if c.ended == "pocket":
        if not c.records:
            return f"the bag already shows the {c.label} pocket, so nothing was pressed"
        return f"the pocket changed to {c.label}"
    if c.ended == "stuck":
        return f"the cursor could not be moved to {c.label}, so nothing was chosen"
    last = c.records[-1] if c.records else None
    if c.ended == "stopped" or last is None or last.button != Button.A:
        then = _phrase(_event(last), {}) if last is not None else "the screen changed"
        return f"while the cursor was moved to {c.label}, {_CURSOR_WORDS.sub('', then)}; nothing was chosen"
    seg = _event(last)
    phrase = _CURSOR_WORDS.sub("", _phrase(seg, {}))
    label = c.label + (f" from the {c.pocket} pocket" if c.pocket else "")
    ma = last.after.mode_state
    if seg.kind == "kept":          # CANCEL on the Pokémon list the game opened after a foe fainted (WP2.22)
        return f"chose {label}: {phrase}"
    if c.label == "CANCEL" and kind(ma) == MENU_KIND and ma.mode == last.before.mode_state.mode \
            and ma.detail != c.detail and c.detail != "party_reorder":
        return f"chose CANCEL: went back to {_PLACE_WORDS.get(ma.detail, 'the previous menu')}"
    if seg.kind == "open" and phrase.startswith(f"answered {c.label}, then ") and c.label not in ("YES", "NO"):
        # TOSS on the item submenu (a question to the stop policy) and then "Throw away ...?"
        return f"chose {label}: {phrase.removeprefix(f'answered {c.label}, then ')}"
    if seg.kind == "answer" and c.label not in ("YES", "NO"):
        # An item's submenu or a shop's BUY / SELL box is a question to the stop policy, but its
        # entries are actions: say where the choice led, not "answered USE".
        ma = last.after.mode_state
        if kind(ma) == MENU_KIND and c.detail in BACK_OUT_QUESTIONS and ma.detail in ("bag", "battle_bag", "pc_items"):
            return f"chose {label}: went back to {_PLACE_WORDS[ma.detail]}"
        if ma.detail == "battle_action_menu" and last.printed and ma.mode == BATTLE:
            # USE on a ball or an item in battle: the turn went by in messages, back to the action menu
            return f"chose {label} and the turn played out"
        if kind(ma) == MENU_KIND:
            return f"chose {label}: {_OPEN_WORDS.get(ma.detail, 'a menu opened')}"
        if kind(ma) == TEXT:
            return f"chose {label}: a message appeared"
        return f"chose {label}: {phrase.removeprefix(f'answered {c.label}, then ')}"
    if (seg.kind in ("chose", "no_pp", "answer", "switch") or phrase.startswith(f"chose {c.label}")) \
            and not c.pocket:
        return phrase
    if seg.kind == "turn":
        return f"chose {label} and the turn played out"
    if seg.kind == "nothing":
        return f"chose {label}, but nothing changed"
    if seg.kind == "pressed":
        return f"chose {label}, with little visible change"
    return f"chose {label}: {phrase}"


def _key_for(ns: "gmode.NamingState", ch: str) -> tuple[int, int, int] | None:
    """(keyboard, row, column) of the key that types ``ch``: on the keyboard shown when it has one
    (a space or a full stop is on both letter keyboards), else on the first that has it; None when no
    keyboard has it."""
    order = [ns.keyboard] + [k for k in range(len(ns.keys)) if k != ns.keyboard]
    for kb in order:
        for r, row in enumerate(ns.keys[kb]):
            if ch in row:
                return kb, r, row.index(ch)
    return None


def _keyboard_words(keys) -> str:
    """The characters of the naming keyboards in words: "A to Z, a to z, 0 to 9, space, . , ! ? ..."."""
    glyphs: list[str] = []
    for kb in (1, 0, 2):            # as the screen first shows them: UPPER, lower, others
        for row in keys[kb] if kb < len(keys) else ():
            glyphs += [g for g in row if g not in glyphs]
    words = []
    for first, last in (("A", "Z"), ("a", "z"), ("0", "9")):
        run = [chr(c) for c in range(ord(first), ord(last) + 1)]
        if all(c in glyphs for c in run):
            words.append(f"{first} to {last}")
            glyphs = [g for g in glyphs if g not in run]
    if " " in glyphs:
        words.append("space")
        glyphs.remove(" ")
    return ", ".join(words + [" ".join(glyphs)] if glyphs else words)


_TURN_REFUSED = {
    "bicycle": "a turn is only made on foot, so get off the bicycle first",
    "cycling_road": "a turn is only made on foot, and you are on the bicycle",
    "surfing": "a turn is only made on foot, and you are surfing",
    "not_free": "you are not free to move",
    "door": "the door is right there, and any press toward it takes you through it",
    "mat": "you are standing on the way out, and any press that way takes you through it",
}


_STARTED = ", where you started"


def _started_there(segs: list[_Seg], r: PressRecord | None, start: Facts) -> list[_Seg]:
    """The events of one press with "where you started" said of a slide or a ride only when the tile it came back to is
    the one the whole act began on (WP7.83, item 106: "Moved 3 steps left, then rode up the slope to (2,62), ..., then
    the slope carried you down to (2,136), where you started" of an act that began at (5,136), Terra T25928)."""
    if r is None:
        return segs
    b, s = r.before.snapshot, start.snapshot
    if (b.map_group, b.map_num, b.x, b.y) != (s.map_group, s.map_num, s.x, s.y):
        for seg in segs:
            seg.phrase = seg.phrase.replace(_STARTED, "")
    return segs


def _turn_events(t: TurnRun) -> list[_Seg]:
    """What one ``turn`` did (see "Turning in place")."""
    way = _DIR_WORD[t.direction]
    if t.ended == "turned":
        return [_Seg("turned", f"turned {way}, without a step")]
    if t.ended == "already":
        return [_Seg("turned", f"you face {way} already, so nothing was pressed")]
    if t.record is not None:         # it moved after all, or a battle or a sign's text came up
        events = _events(t.record)
        first = events[0] if events else None
        if first is not None and first.kind not in ("move", "blocked") and not first.phrase.startswith("turned "):
            events.insert(0, _Seg("turned", f"turned {way}"))
        elif first is not None:
            events[0] = _replace(first, kind="turned") if first.kind not in ("move", "blocked") else first
        return events
    return [_Seg("turned", f"did not turn {way}: {_TURN_REFUSED[t.ended]} (nothing was pressed)")]


def _type_phrase(t: TypeRun) -> str:
    """What one type did (see "Typing a name"): the name the game holds after it, or why nothing was
    confirmed and what the screen takes."""
    text = t.text
    if t.ended == "no_screen":
        return f'could not type "{text}" because {t.reason}'
    if t.ended == "refused":
        if t.reason == "too_long":
            return (f'"{text}" has {len(text)} letters, but {t.title or "this name"} takes at most {t.most}, '
                    "so nothing was typed")
        lacks = " ".join(f'"{c}"' for c in t.missing)
        return (f"the keyboard of this screen has no {lacks}, so nothing was typed. It has {t.allowed}, "
                f"and the name takes at most {t.most} letters")
    if t.ended in ("stuck", "stopped"):
        so_far = f'; the name on the screen is "{t.name}"' if t.name else ""
        return f'while typing "{text}", {t.reason}, so no name was confirmed{so_far}'
    held = f'"{t.result}"' if t.result else "unknown"
    if not text:
        return f"confirmed with nothing typed: the naming screen closed, and the name is {held}"
    if t.result is not None and t.result != t.name:
        return f'typed "{text}": the naming screen closed, but the name the game holds is {held}'
    return f'typed "{text}": the naming screen closed with the name {held}'


def _cut_sentence(c: ChooseRun, end: Facts | None = None) -> str:
    """The items of a reply left unrun after a choose whose A stopped the act (see "A chain of
    chooses"): a yes/no question is never answered by what was sent before it was seen. ``end``: the facts the
    act ended on; the sentence says what is open then (WP7.74: "The screen changed after NO" after the foe sent
    out its next Pokémon and the battle menu came back, Terra T12264, T12288, T13082; after a field SWITCH, when
    the Pokémon list was back, T12963, T13077, T13163). It asks for the items again now only when the first of them
    (``ChooseRun.cut_first``) can work on the screen that is open (WP7.95, item 172: Luna T68208 sent FIGHT, CUT and
    a walk_to, Venusaur was fully paralysed, and the walk was to be sent "again now that the battle menu is open");
    a walk left unrun at the battle menu is to be sent once the battle is over."""
    n = c.cut
    what = "the action you sent after it was" if n == 1 else f"the {n} actions you sent after it were"
    them = "it" if n == 1 else "them"
    if c.held == "yes_no":
        return f"A yes/no question came up after {c.label}, so {what} not run: answer it yourself."
    first = getattr(c, "cut_first", None)      # None: not known, as before WP7.95
    on_menu = first is None or isinstance(first, (Button, Choose))       # what a menu on screen takes
    ms = end.mode_state if end is not None else None
    if ms is not None and ms.idle:
        if ms.detail == "battle_action_menu":
            head = f"The battle menu was open again after {c.label}, so {what} not run"
            if not on_menu:
                return f"{head}: send {them} again once the battle is over." if isinstance(first, FIELD_ONLY) \
                    else f"{head}."
            if c.detail in ("yes_no", "battle_yes_no"):
                return f"{head}: send {them} again now."
            # WP7.92 (item 158): SEND OUT after a faint, SHIFT, an item used in battle (Terra T33449, T33504)
            return f"{head}: send {them} again now that the battle menu is open."
        if ms.detail == "quantity":
            # WP7.92 (item 158): an item chosen from the Mart's list (Terra T33480 sent the amount's presses with it)
            head = f"The quantity box was open after {c.label}, so {what} not run"
            return f"{head}: send {them} again now that it is open." if first is None or isinstance(first, Button) \
                else f"{head}."
        if kind(ms) == FIELD and ms.text is None:
            head = f"You could move again after {c.label}, so {what} not run"
            return f"{head}." if isinstance(first, (Choose, TypeName)) else f"{head}: send {them} again now."
        if ms.detail == "party_menu" and c.detail == "party_reorder":
            head = f"The Pokémon list was back after {c.label}, so {what} not run"
            return f"{head}: send {them} again now." if on_menu else f"{head}."
    return f"The screen changed after {c.label}, so {what} not run."


FIELD_ONLY = (WalkTo, GoTo, Explore, ClaimTest, Turn)
"""The actions that work only while the player can move (``_cut_sentence``, WP7.95)."""


def _not_run_sentence(event: str | None, item, start: Facts, at_stop: Facts, end: Facts, n: int,
                      first=None) -> str | None:
    """The sentence for the actions of a reply an act's stop event left unrun (WP7.48), in the words of
    ``_cut_sentence``: "The start menu opened after START, so the action you sent after it was not run:
    send it again now that the menu is open." ``item`` is what ran last (a press record, a walk, a
    choose or a type), ``start`` and ``at_stop`` the facts before it and when the act stopped, ``end``
    the facts at the end of the act (after any auto-advance), ``n`` the actions not run, ``first`` the
    first of them as sent (a ``Button`` or a walk; "now that you can move" is said only for a move:
    item 127, Luna T55620 sent B, START and a choose, and START closed the menu the choose was for). None for a
    choose that chose something (``_cut_sentence`` speaks for it) or when nothing was left."""
    if n < 1 or item is None:
        return None
    if isinstance(item, ChooseRun) and event not in (CHOICE_FAILED, MAP_CHANGED):
        return None
    if isinstance(item, ChooseRun):
        label = item.label or item.name      # the text it led to was paged and ended in another place (WP8.59)
    elif isinstance(item, PagedRun):
        label = "the text"
    elif isinstance(item, PressRecord):
        label = item.button.value
    elif isinstance(item, DetourRun):
        label = "the walk around the block"
    elif isinstance(item, ExploreRun):
        label = "the explore"
    elif isinstance(item, ClaimTestRun):
        label = "the test"
    elif isinstance(item, GoRun):
        label = "the go_to"
    elif isinstance(item, WalkRun):
        label = "the walk_to"
    elif isinstance(item, TypeRun):
        label = "the name you typed"
    elif isinstance(item, TurnRun):
        label = "the turn"
    else:
        label = "it"
    cap = label[0].upper() + label[1:]
    b, a, e = start.mode_state, at_stop.mode_state, end.mode_state
    kb, ka = kind(b), kind(a)
    tail = ""
    what = "the action you sent after it was" if n == 1 else f"the {n} actions you sent after it were"
    if event in (WALK_FAILED, CHOICE_FAILED, NAME_FAILED, TURN_FAILED, EXPLORE_UNAVAILABLE, TEST_UNAVAILABLE):
        # the item's own phrase has just said it could not be done
        return f"{what[0].upper()}{what[1:]} not run either."
    if event == BLOCKED:
        head = f"{cap} was blocked"
    elif event == MAP_CHANGED:
        head = f"The place changed after {label}"
    elif a.mode == BATTLE and b.mode != BATTLE:
        head = f"A battle started after {label}"
    elif b.mode == BATTLE and a.mode != BATTLE:
        head = f"The battle ended after {label}"
    elif ka == FIELD and kb != FIELD:
        head = f"{'The text' if kb == TEXT else 'The menu'} closed after {label}"
        if kind(e) == FIELD and (first in DIRECTIONS or isinstance(first, WALKS) and not isinstance(first, (Choose, TypeName))):
            tail = "now that you can move"
    elif a.detail == "start_menu" or ka == MENU_KIND:
        if a.detail != "start_menu":
            head = f"A menu opened after {label}"
        elif kb == FIELD:
            head = f"The start menu opened after {label}"
        else:
            head = f"You were back in the start menu after {label}"
        # a walk cannot be sent to a menu (WP7.49: T2044 sent FIGHT, A and a walk_to; the turn played out
        # and the action menu opened, and "send it again now that the menu is open" was said of the walk)
        if e.detail == a.detail and e.idle and (first is None or isinstance(first, (Button, Choose))):
            tail = "now that the menu is open"
    elif ka == QUESTION:
        head = f"A question came up after {label}"
    elif ka == TEXT:
        head = f"A message appeared after {label}"
    else:
        head = f"A new screen opened after {label}"
    if tail:
        return f"{head}, so {what} not run: send {'it' if n == 1 else 'them'} again {tail}."
    return f"{head}, so {what} not run."


GO_FAILED_OUTCOMES = ("unknown", "ambiguous", "no_route", "no_places")
GO_FAILED_ENDINGS = ("no_way", "moved_off", "blocked")
"""How a go_to's walk ended when the trip cannot go on by sending it again unchanged (``journey_of``, WP8.48)."""
"""``GoRun.outcome`` values of a go_to that means no place a way is known to (``ActResult.journey``)."""


def journey_of(walks: Sequence[WalkRun]) -> dict[str, Any] | None:
    """``ActResult.journey`` (WP8.47): what the last ``go_to`` of the act did, in the core's keys; None when the
    act ran none. ``next`` is the next place as the result names it ("next through X"), only while more than
    one exit is left; ``failed`` is a name with no known way, no walk found, no way on after an exit, or a walk that
    ended for good (``GO_FAILED_ENDINGS``: blocked after its replans, or ended off its plan, WP8.48); a walk cut
    short by a battle or a dialog (``stopped``), one that could not start because the game was busy (``not_free``)
    or that hit its step cap (``cap``) is not failed: the same go_to goes on."""
    goes = [w for w in walks if isinstance(w, GoRun)]
    if not goes:
        return None
    g = goes[-1]
    crossed = g.entered is not None
    failed = (g.outcome in GO_FAILED_OUTCOMES or g.ended in GO_FAILED_ENDINGS
              or (crossed and not g.reached and g.next_up is None))
    left: int | None = None
    nxt: str | None = None
    if g.reached:
        left = 0
    elif crossed and g.next_up is not None:
        left = g.next_up[0]
        if left > 1:
            nxt = _shortener(g.entered)(g.next_up[1])
    return {"to": g.goal if g.outcome in ("go", "here") else None, "crossed": crossed,
            "arrived": bool(g.reached), "failed": bool(failed), "left": left, "next": nxt,
            "walk": g.ended}


def _go_phrase(w: GoRun) -> str:
    """What one go_to did, in the words of "Going to a place" (module docstring), then the sentence on the
    other parts of a place sent by its plain name (WP7.45)."""
    line = _go_phrase_core(w)
    return f"{line}. {w.note}" if w.note else line


def _go_phrase_core(w: GoRun) -> str:
    q = w.place
    if w.ended == "not_free":
        return f'could not go to "{q}" because {w.reason}'
    if w.outcome == "no_places":
        return f'could not go to "{q}": no places are known here'
    more = f", and {w.more} more" if w.more else ""
    if w.outcome == "unknown":
        if w.names:
            line = f'"{q}" is not a place you have been to; places you can go to: {", ".join(w.names)}{more}'
        else:
            line = f'"{q}" is not a place you have been to, and no way to another place is known from here yet'
        for place, x, y, text in w.signs:
            line += f'. A sign you read in {place}, at ({x},{y}), says "{text}"'
        return line
    if w.outcome == "ambiguous":
        if w.more:
            return f'"{q}" could mean {", ".join(w.names)}{more}; send one of these names'
        return f'"{q}" could mean {_or(w.names)}; send one of these names'
    short = w.short or (lambda name: name)
    goal = short(w.goal)
    if w.outcome == "here":
        return f"you are already in {goal}"
    if w.outcome == "no_route":
        # WP7.74: the ferries and Fly were used, and "already used" read false; the review of Dec 12, 2026: what
        # ``PlaceGuide`` follows is exits whose destination the memory knows and the ground between them. WP7.76: the
        # reason itself (``PlaceGuide.why_no_route``); Fly and boats only when no exit used leads into the place
        if w.route_why:
            return f"no way to {goal} is known from here: {w.route_why}"
        return (f"no way to {goal} is known from here: go_to only follows exits whose other end you know (ones you "
                "went through or came out of) and the ground between them")
    t = goal if w.toward == w.goal else f"{short(w.toward)} on the way to {goal}"
    n = w.steps
    steps = f"{n} step" if n == 1 else f"{n} steps"
    of = steps if n >= w.planned else f"{n} of {w.planned} steps"
    end = f"({w.end[0]},{w.end[1]})" if w.end is not None else ""
    if w.entered is not None:
        fell = w.records[-1].fell if w.records else None
        if fell is not None:           # WP7.78
            line = (f"walked {steps}, then " if n else "") + f"{_fell_words(fell)} {w.entered}"
        else:
            line = f"walked {steps} and entered {w.entered}" if n else f"entered {w.entered}"
        if w.reached:
            return line
        there = _shortener(w.entered)
        g = there(w.goal)
        if w.next_up is None:
            return f"{line}. No way on to {g} is known from here"
        left, nxt = w.next_up
        if left == 0:            # a walk over a ledge leads into it (WP7.66)
            return f"{line}. {g} is a walk from here, with no exit: send the same go_to again to go on"
        if left <= 1:
            return f"{line}. {g} is through the next exit: send the same go_to again to go on"
        return f"{line}. On the way to {g}: next through {there(nxt)}. Send the same go_to again to go on"
    if w.ended == "arrived" and w.pads:          # a warp pad into another part of this place (WP7.64)
        line = _pad_words(w, steps)
        if w.reached:
            return line
        if w.next_up is None:
            return f"{line}. No way on to {goal} is known from here"
        left, nxt = w.next_up
        if left == 0:
            return f"{line}. {goal} is a walk from here, with no exit: send the same go_to again to go on"
        if left <= 1:
            return f"{line}. {goal} is through the next exit: send the same go_to again to go on"
        return f"{line}. On the way to {goal}: next through {short(nxt)}. Send the same go_to again to go on"
    if w.ended == "arrived" and is_walk(w.link):     # into a part of this place a ledge leads into (WP7.66)
        line = f"walked {steps} to {end}, into {goal}" if n else f"stepped into {goal} at {end}"
        return line if w.reached else f"{line}. No way on to {goal} is known from here"
    then = _walk_then(w)
    if w.ended == "no_way":
        if n == 0:
            return f"no way was found from here to the {w.link.label}, toward {t}" + _why_words(w.why, None)
        # WP7.80: with why, as a walk_to says it (Terra T22612: two pacing Black Belts in the gap, nobody named)
        return f"walked {of} toward {t}, then no way on was found from {end}" + _why_words(w.why, None)
    if w.ended == "stopped":
        if n == 0:
            return f"started toward {t}{then}"
        return f"walked {of} toward {t}{then}"
    if w.ended == "blocked":
        return _walk_blocked(f"toward {t}", n, of, end)
    if w.ended == "cap":
        return (f"walked {of} toward {t}; one walk goes at most {pathfind.MAX_WALK_STEPS} steps, "
                f"so send the same go_to again to go on")
    if w.ended == "surf":
        return _surf_words(w, f"toward {t}", steps)
    return f"walked {steps} toward {t} and ended at {end}"     # moved_off


def _surf_words(w: WalkRun, toward: str, steps: str) -> str:
    """A walk that stopped at the shore its way goes on from over water (WP7.64): where, and the water faced."""
    water = f"({w.surf[0]},{w.surf[1]})"
    end = f"({w.end[0]},{w.end[1]})" if w.end is not None else water
    if w.steps == 0:
        return f"the way {toward} goes on over the water at {water}, next to you"
    return f"walked {steps} to {end}, where the way {toward} goes on over the water at {water}"


def _pad_words(w: WalkRun, steps: str) -> str:
    """A walk that ended on a warp pad of this map (WP7.64): ``walked 15 steps and stepped onto (29,14), which moved
    you to (32,20) in this same place``."""
    pad, there = w.pads[-1]
    moved = f"stepped onto ({pad[0]},{pad[1]}), which moved you to ({there[0]},{there[1]}) in this same place"
    return f"walked {steps} and {moved}" if w.steps else moved


def describe(records: list[PressRecord], buttons: list[tuple[Button | WalkTo | GoTo | Choose, int]],
             presses: Sequence[Press | WalkTo | GoTo | Choose], start: Facts, end: Facts, first_settle: Settle,
             auto_records: list[PressRecord] | None = None, auto: dict[str, Any] | None = None,
             *, timeline: list[PressRecord | WalkRun | ChooseRun] | None = None) -> str:
    """The feedback line (see the module docstring). ``timeline`` is the model's presses
    and walks in order (default: ``records``, with no walks); a walk is told as one phrase
    and its own presses are never listed."""
    auto_records = auto_records or []
    auto_line = _auto_sentence(auto_records, auto) if auto is not None else ""
    if timeline is None:
        timeline = list(records)
    if not timeline:
        line = "No buttons were pressed."
        if not auto_records:
            return line
        line += " " + auto_line
        extras = _changes(auto_records, start, end)
        if extras:
            line += " " + " ".join(extras)
        return line
    segs = _merge([s for t in timeline
                   for s in ([_Seg("walk", _walk_phrase(t))] if isinstance(t, WalkRun)
                             else [_Seg("walk", _test_phrase(t))] if isinstance(t, ClaimTestRun)
                             else [_Seg("choose", _choose_phrase(t))] if isinstance(t, ChooseRun)
                             else [_Seg("paged", _paged_phrase(t))] if isinstance(t, PagedRun)
                             else [_Seg("type", _type_phrase(t))] if isinstance(t, TypeRun)
                             else _started_there(_turn_events(t), t.record, start) if isinstance(t, TurnRun)
                             else _started_there(_events(t), t, start))])
    # text paged before an item (WP7.49) is told where it happened; its readings count for the changes
    records = _in_order(records, [t for t in timeline if isinstance(t, PagedRun)])
    requested = {i: Press(Button(p.button), p.count) for i, p in enumerate(presses) if not isinstance(p, WALKS)}
    executed = [t.button for t in timeline if isinstance(t, PressRecord)]
    if all(s.kind == "nothing" for s in segs):
        line = f"Nothing changed after {_press_list(executed)}."
        if all(s.on_text for s in segs):
            line = f"Nothing changed after {_press_list(executed)}: a text box was still on the screen."
    else:
        phrases = []
        for i, seg in enumerate(segs):
            text = _phrase(seg, requested)
            if i and seg.kind == "move" and segs[i - 1].kind == "move":
                text = text.removeprefix("moved ")
            phrases.append(text)
        if len(phrases) > FEEDBACK_SEGMENTS:
            phrases = phrases[:2] + ["..."] + phrases[-(FEEDBACK_SEGMENTS - 3):]
        body = ", then ".join(phrases)
        last = timeline[-1]
        if segs[-1].kind == "push" and isinstance(last, PressRecord) and last.after.snapshot is not None:
            # item 126: the boulder went one tile and the player did not (Luna T55970 pushed, then took the step of
            # T55971 for the next push); a push followed by more of the same act shows it by itself
            body += f", and you stayed at ({last.after.snapshot.x},{last.after.snapshot.y})"
        if segs[0].kind in ("move", "blocked", "walk", "choose", "type", "paged", "push", "turned"):
            line = body[0].upper() + body[1:] + "."
        else:
            line = f"Pressed {_press_list(executed)}: {body}."
    if auto_line:
        line += " " + auto_line
    extras = _changes(records + auto_records, start, end, foe_told="came out in place of" in line)
    if extras:
        line += " " + " ".join(extras)
    caps = [r for r in records if r.settle.how == "cap" and r.walk is None and r.choose is None and r.typing is None
            and not r.auto]
    if caps:
        line += f" The game was still busy after {_press_list([r.button for r in caps])}."
    if any(r.settle.how == "cap" and r.choose is not None for r in records):
        line += " The game was still busy during the choice."
    if any(r.settle.how == "cap" and r.walk is not None for r in records):
        line += " The game was still busy during the walk."
    return line


def _in_order(records: list[PressRecord], pagings: list[PagedRun]) -> list[PressRecord]:
    """The act's own press records with the auto presses of text paged before an item (WP7.49) where
    they were made."""
    out: list[PressRecord] = []
    i = 0
    for p in pagings:
        out += records[i:p.at]
        out += p.records
        i = p.at
    return out + records[i:]


_TRAVEL_CHANGES = {
    (None, "surfing"): "You are surfing now.", ("surfing", None): "You got out of the water and are on foot.",
    (None, "bicycle"): "You got on the bicycle.", ("bicycle", None): "You got off the bicycle.",
    ("bicycle", "surfing"): "You are surfing now.", ("surfing", "bicycle"): "You got on the bicycle.",
}


SURF_BADGE = 4
"""Index of the Soul Badge (``FLAG_BADGE05_GET``) in ``Snapshot.badges``: Surf is used in the field only with it
(``GetInteractedWaterScript``, src/field_control_avatar.c)."""
STRENGTH_BADGE = 3
"""Index of the Rainbow Badge (``FLAG_BADGE04_GET``), which Strength needs in the field (WP7.77)."""


def surf_usable(facts: Facts) -> bool:
    """The party can Surf in the field: the Soul Badge is held and a party member knows SURF (``PartyHasMonWithSurf``
    checks every member, eggs too; WP7.64). Read from the facts only; the player surfing now does not matter."""
    return _field_move_usable(facts, "SURF", SURF_BADGE)


def strength_usable(facts: Facts) -> bool:
    """The party can use Strength in the field: the Rainbow Badge is held and a party member knows STRENGTH (pret
    ``EventScript_StrengthBoulder``: ``FLAG_BADGE04_GET``, ``checkpartymove MOVE_STRENGTH``; WP7.77)."""
    return _field_move_usable(facts, "STRENGTH", STRENGTH_BADGE)


def _field_move_usable(facts: Facts, move: str, badge: int) -> bool:
    badges = getattr(getattr(facts, "snapshot", None), "badges", None) or ()
    if len(badges) <= badge or not badges[badge]:
        return False
    return any(getattr(m, "state", None) == "ok"
               and any((getattr(s, "name", None) or "").upper() == move for s in (getattr(m, "moves", None) or ()))
               for m in getattr(facts, "party", None) or ())


SURF_PRESS = " You face it now: press A to Surf."
NO_SURF = " Surf cannot be started on this water."
"""Water whose metatiles are none to the game's Surf (``tilemap._surf_terrain``, WP7.82): A does nothing at it, and SURF
from the Pokémon list answers "Let's enjoy cycling!"."""
LIT_SENTENCE = "It is light here now: the dark is gone and the whole screen can be seen."
"""WP7.92 (item 157): an act that began in the dark (``tilemap.flash_level`` not 0) and ended on the same map in full
light (the level the game sets to 0 when Flash is used from the party menu, ``EventScript_FldEffFlash``). Terra used
FLASH in Rock Tunnel B1F (T33748) and read only "chose FLASH: the menu closed and you can move"."""

SURF_HINT = "To go on over the water, face it and press A to Surf."
"""Said after a walk that stopped at a shore its way goes on from over water (WP7.64)."""


WATERFALL_BADGE = 6
"""Index of the Volcano Badge (``FLAG_BADGE07_GET``), which ``GetInteractedWaterScript`` asks for (WP7.78)."""

WATERFALL_HINT = "To go up it, come to it from below with a step UP, then press A to use Waterfall"
"""How the game's own check is met (``IsPlayerSurfingNorth``: the last move was north; WP7.78)."""


def waterfall_usable(facts: Facts) -> bool:
    """The party can go up a waterfall: the Volcano Badge is held and a member knows WATERFALL (WP7.78)."""
    return _field_move_usable(facts, "WATERFALL", WATERFALL_BADGE)


def _surfing(facts: Facts) -> bool:
    """The facts read the player surfing (``data["travel"]``, WP7.61)."""
    return ((getattr(facts, "data", None) or {}).get("travel") or {}).get("way") == "surfing"


def _travel_sentence(start: Facts, end: Facts, records: "list[PressRecord] | tuple" = ()) -> str | None:
    """How the player's way of moving changed over the act (``facts.read_travel``; WP7.61), or None. An act that began
    and ended on foot with a swim between says so (item 149): after YES to Surf and 8 steps up (Luna T58472) nothing was
    said, and the next reply began "I'm on the water route"."""
    if BATTLE in (getattr(start, "mode", None), getattr(end, "mode", None)):
        return None                     # the field's way of moving is not read in a battle
    way0 = ((getattr(start, "data", None) or {}).get("travel") or {}).get("way")
    way1 = ((getattr(end, "data", None) or {}).get("travel") or {}).get("way")
    if way0 is None and way1 is None and any(_surfing(f) for r in records for f in (r.before, r.after)):
        return "You surfed, then got out of the water and are on foot."
    if way0 == way1:
        return None
    return _TRAVEL_CHANGES.get((way0, way1))


def _itemfinder_sentences(records: list[PressRecord]) -> list[str]:
    """What the Itemfinder played and drew, as a player sees and hears it (WP7.82): the game's text says only that it
    responds (Terra used it some 60 times on Route 13 and was never told the arrow). Never what or where the item is.
    An arrow that points the way the player faces says so (item 113): on the item's own tile the game has no direction and
    draws it that way (``CreateArrowSprite``, DIR_NONE), and Terra, standing there (T26250), read "down" as a place."""
    out = []
    for r in records:
        for w in r.passed:
            if w.startswith(PASSED_ITEMFINDER):
                n, way = w.removeprefix(PASSED_ITEMFINDER).split(":")
                times = "once" if n == "1" else f"{n} times"
                out.append(f"The Itemfinder dinged {times}, " + (
                    "with a star over you each time and no arrow." if way == "star"
                    else f"each time with an arrow pointing {way} ({_COMPASS[way]})"
                         + (", the way you are facing." if r.after.snapshot.facing == way else ".")))
    return out


def _new_battle(before: Facts, after: Facts) -> bool:
    """Two battle readings with nothing of the field read between them belong to two battles (WP7.82): none of the foes
    of the one is in the other, and one of the battles is against wild Pokémon, which nobody sends out or calls back."""
    b, a = before.battle, after.battle
    if b is None or a is None or (b.is_trainer and a.is_trainer):
        return False
    were, are = ({x.personality for x in f.opponents if not x.absent} for f in (b, a))
    return bool(were) and bool(are) and not were & are


def _battle_spans(records: list[PressRecord]) -> list[tuple[Facts, Facts]]:
    """The first and last battle reading of each battle the act was in, in order: a field reading between two
    battle readings ends one battle (WP7.75: a RUN that got away and a walk into a new wild battle in one act
    compared the first battle's foe with the second's: "Foe Geodude left the battle and foe Onix came out",
    Luna T40158, and about 1,000 turns of Terra's first Victory Road). So does a reading with another wild Pokémon
    (``_new_battle``): on a slope the bicycle rolls into the next wild battle before the field was ever read ("Foe Spearow
    left the battle and foe Spearow came out (HP 100%)", Terra T24401, T24403)."""
    spans: list[list[Facts]] = []
    field_between = False
    for r in records:
        for f in (r.before, r.after):
            if f.battle is not None:
                if not spans or field_between or _new_battle(spans[-1][1], f):
                    spans.append([f, f])
                    field_between = False
                else:
                    spans[-1][1] = f
            elif spans and f.mode == OVERWORLD:
                field_between = True
    return [(a, b) for a, b in spans]


def _changes(records: list[PressRecord], start: Facts, end: Facts, foe_told: bool = False) -> list[str]:
    """Money, bag, party, level and HP changes over the whole act, as short sentences. None for an act
    that began in the new-game intro (WP7.40): the save blocks held nothing yet, and the money the new
    game starts with is not something that happened."""
    if (getattr(start, "data", None) or {}).get("intro"):
        return []
    out = []
    s0, s1 = start.snapshot, end.snapshot
    battle_first = next((r.before for r in records if r.before.battle is not None), None)
    battle_last = None
    for r in records:
        for f in (r.before, r.after):
            if f.battle is not None:
                battle_last = f
    if battle_first is None:
        battle_first = next((r.after for r in records if r.after.battle is not None), None)
    fainted = frozenset(x.personality for r in records for f in (r.before, r.after) if f.battle is not None
                        for x in f.battle.opponents if not x.absent and x.hp == 0)
    spans = _battle_spans(records) or [(battle_first, battle_last)]
    hps = [h for a, b in spans for h in [_battle_changes(a, b, foe_told, fainted)] if h]
    hp = "; ".join(hps) or None
    out += _foe_turn_sentences(records, end)
    for h in hps:       # WP7.75: one sentence per battle the act was in
        out.append(h[0].upper() + h[1:] + ".")
    # WP2.28: the party members on the field at the act's first or last battle reading; the others' HP
    # changes are told from the party (a Revive or Max Potion used on a benched or fainted member)
    fielded = {x.personality for span in spans for f in span if f is not None and f.battle is not None
               for x in f.battle.player if not x.absent}
    got_badges = [f"{BADGE_NAMES[i]} Badge" for i, (was, now) in enumerate(zip(getattr(s0, "badges", ()), getattr(s1, "badges", ())))
                  if now and not was and i < len(BADGE_NAMES)]
    if got_badges:   # Dec 8, 2026: gym wins told money and TMs but never the badge (Codex audit, sol T508, T956)
        out.append(f"You received the {' and the '.join(got_badges)}.")
    if s0.money != s1.money:
        out.append(f"Money {s0.money}→{s1.money}.")
    if getattr(s0, "coins", 0) != getattr(s1, "coins", 0):      # the Game Corner's coins (WP2.28)
        out.append(f"Coins {s0.coins}→{s1.coins}.")
    travel = _travel_sentence(start, end, records)
    if travel:
        out.append(travel)
    out += _itemfinder_sentences(records)
    bag0, bag1 = _bag_counts(s0), _bag_counts(s1)
    got = [f"{name} x{n - bag0.get(name, 0)}" for name, n in bag1.items() if n > bag0.get(name, 0)]
    lost = [f"{name} x{n - bag1.get(name, 0)}" for name, n in bag0.items() if bag1.get(name, 0) < n]
    if got:
        out.append("Bag gained " + ", ".join(got) + ".")
    if lost:
        out.append("Bag lost " + ", ".join(lost) + ".")
    by_pid = {m.personality: m for m in start.party if m.usable}
    pp: list[str] = []
    healed = _healed_sentence(records, start, end)
    wipe = _after_wipe(records, end)
    # WP7.88 (item 155): members the game itself healed from 0 HP (a white-out, or the full heal after the Champion
    # with no item used) were told "(revived)", which reads as a Revive (Terra T31973, T32143)
    game_heal = bool(wipe) or (healed is not None and not lost)
    traded = _trade_sentence(records, start, end)      # WP2.29: an in-game trade
    # WP2.30: a Pokémon that was in a PC box or in hand there was withdrawn, not met: the press says so
    pc = {p for r in records for v in (_box_view(r.before.mode_state), _box_view(r.after.mode_state)) if v is not None
          for p in (*(v.stored or {}), *([v.hand.personality] if v.hand else []))}
    if traded:
        out.append(traded)
    for m in end.party:
        if not m.usable:
            continue
        old = by_pid.get(m.personality)
        name = shown_member(m)                        # as the party lines name it
        if old is None:
            if not traded and m.personality not in pc:
                out.append(f"{name[0].upper()}{name[1:]} joined the party.")
            continue
        if getattr(m, "is_egg", False):
            continue                                  # an egg's fields are not shown to the player
        if getattr(old, "is_egg", False):
            out.append(f"The Egg hatched: it is a {m.species}.")      # WP2.30
            continue
        if m.species != old.species:
            out.append(f"{_display_name(old.species, old.nickname)} evolved into {m.species}.")
        if m.level > old.level:
            out.append(f"{name} grew to Lv {m.level}.")
        learned = _moves_learned(old, m)
        if learned:
            out.append(f"{name} {learned}.")
        in_battle = start.mode == BATTLE or end.mode == BATTLE or hp
        if m.hp != old.hp and not in_battle:
            out.append(f"{name} HP {old.hp}→{m.hp}/{m.max_hp}.")
        elif m.hp != old.hp and battle_first is not None and m.personality not in fielded:
            out.append(f"{name} (not on the field) HP {old.hp}→{m.hp}/{m.max_hp}"
                       + (" (revived)." if old.hp == 0 and not game_heal else " (fainted)." if m.hp == 0 else "."))
        out += _status_sentences(old, m)
        pp += _pp_sentences(old, m)
    for a, b in spans:
        out += _confusion_sentences(a, b)
    if not healed and not wipe:
        out += pp
    return out + wipe + ([healed] if healed else [])


def _trade_sentence(records: list[PressRecord], start: Facts, end: Facts) -> str | None:
    """"You traded SPEAROW for CH'DING (Farfetch'd)." after an act in which an in-game trade scene ran (a reading
    of detail ``trade``) and the party lost a member and gained one (WP2.29: until then only "CH'DING (Farfetch'd)
    joined the party.", and the Pokémon sent away was told nowhere); None otherwise."""
    if not any(f.mode_state.detail == "trade" for r in records for f in (r.before, r.after)):
        return None
    now = {m.personality for m in end.party if m.usable}
    was = {m.personality for m in start.party if m.usable}
    gone = [shown_member(m) for m in start.party if m.usable and m.personality not in now]
    came = [shown_member(m) for m in end.party if m.usable and m.personality not in was]
    if not gone or not came:
        return None
    return f"You traded {' and '.join(gone)} for {' and '.join(came)}."


def _script_moved_sentence(records: list[PressRecord], end: Facts, climbed=None) -> str | None:
    """"The game moved you from (36,11) to (36,13)." when, after the last press of the act that moved the player (a
    direction press, or a walk's), a press that is not a move (A, B, START or SELECT, the model's or
    auto-advance's) was followed by the player standing on another tile of the same map, and the act ended
    out of battle on that map and not where that press began; else None (WP7.50). From the positions RAM
    gave at the settled readings only. Qwen 4 35B's game of Dec 5, 2026: at the locked Viridian Gym door,
    "Walked 50 steps to (36,11), then a dialog opened. The text was advanced for you (1 box), and you can
    move again." while the door's script walked the player back to (36,13) (T4315, and 8 more times). The tile the
    message came at is named since item 141: a walk_to the old man at (34,11) was stopped at (22,11) by the one lying
    beside it, the result named only (34,11), and Qwen 4 kept "an old man at (34,11) blocks the path north" in its
    memory to the end (Dec 14, 2026, T159)."""
    if end.mode == BATTLE or (getattr(end, "data", None) or {}).get("credits"):
        return None
    since: tuple[int, int, int, int] | None = None     # where the player stood before the game moved them
    up = False                        # the move was a climb up a waterfall (``climbed``, WP7.78)
    for r in records:
        b, a = r.before.snapshot, r.after.snapshot
        if r.button in DIRECTIONS or any((getattr(f, "data", None) or {}).get("credits") for f in (r.before, r.after)):
            since = None              # the player's own move: the feedback tells it; the credits' scenery (WP7.88)
            continue
        here, there = (b.map_group, b.map_num, b.x, b.y), (a.map_group, a.map_num, a.x, a.y)
        if _surfing(r.after) and not _surfing(r.before):
            since = None              # the jump onto the water when Surf starts: the feedback says so (WP7.64)
            continue
        if here[:2] != there[:2]:
            since = None              # another map: the feedback says where
        elif here != there and since is None:
            since = here
            up = climbed is not None and _surfing(r.before) and _surfing(r.after) and climbed(here, there)
    e = end.snapshot
    if since is None or since[:2] != (e.map_group, e.map_num) or since[2:] == (e.x, e.y):
        return None
    if up:
        return f"You went up the waterfall to ({e.x},{e.y})."
    return f"The game moved you from ({since[2]},{since[3]}) to ({e.x},{e.y})."


def read_clearables(bridge, profile) -> dict[tuple[int, int, int], tuple[str, int, int]]:
    """The loaded objects that a field move clears (a small tree, a cracked rock: ``explore.CLEARED_VERBS``; a
    boulder that falls through a hole is told by the push, WP7.61), as (map group, map number, local id) -> (word,
    x, y). Read from ``gObjectEvents``; never steps the emulator (WP7.66)."""
    from harness.gen3.explore import CLEARED_VERBS
    try:
        raw = bridge.read_range(profile.symbol("gObjectEvents"), OBJECT_EVENT_SIZE * OBJECT_EVENTS_COUNT)
        me = bridge.read8(profile.symbol("gPlayerAvatar") + AVATAR_OBJECT_ID)
    except Exception:  # noqa: BLE001 - a made-up bridge (tests)
        return {}
    out = {}
    words: dict[int, str] = {}
    for k in range(OBJECT_EVENTS_COUNT):
        base = k * OBJECT_EVENT_SIZE
        if not raw[base + OBJ_FLAGS0] & 1 or k == me:
            continue
        gfx = raw[base + OBJ_GRAPHICS_ID]
        if gfx not in words:
            words[gfx] = object_word(bridge, profile, gfx)[0]
        if words[gfx] not in CLEARED_VERBS:
            continue
        x, y = (v - MAP_OFFSET for v in struct.unpack_from("<hh", raw, base + OBJ_CURRENT))
        out[(raw[base + OBJ_MAP_GROUP], raw[base + OBJ_MAP_NUM], raw[base + OBJ_LOCAL_ID])] = (words[gfx], x, y)
    return out


def _cleared_sentences(before: dict, after: dict, end: Facts) -> list[str]:
    """"The small tree at (19,24) is gone." for each such object loaded when the act began and not at its end,
    on the map the act ended on, out of battle, with its tile on the screen there (an object off the screen is
    unloaded by walking away, not cleared) (WP7.66). Luna's game: "Chose CUT: the menu closed and you can move."
    (T5485, T5587) and "Answered YES. ... and you can move again." (T5357) said nothing of the tree."""
    if end.mode == BATTLE:
        return []
    e = end.snapshot
    out = []
    for (g, n, lid), (word, x, y) in sorted(before.items(), key=lambda i: (i[1][2], i[1][1])):
        if (g, n) != (e.map_group & 0xFF, e.map_num & 0xFF) or (g, n, lid) in after:
            continue
        if -VIEW_LEFT <= x - e.x <= VIEW_RIGHT and -VIEW_UP <= y - e.y <= VIEW_DOWN:
            out.append(f"The {word} at ({x},{y}) is gone.")
    return out


def _full(m) -> bool | None:
    """Party member ``m`` has full HP, every move at full PP and no status condition; None when a move's
    full PP is not known."""
    if any(s.max_pp is None for s in m.moves):
        return None
    return m.hp == m.max_hp and not m.status and all(s.pp >= s.max_pp for s in m.moves)


HEALED = "Your party is fully healed: HP and PP are full and no status conditions are left."
"""Said after an act that left the party fully healed when it began otherwise (``_healed_sentence``)."""


def _healed_sentence(records: list[PressRecord], start: Facts, end: Facts) -> str | None:
    """``HEALED`` when the act began with some party member below full HP or PP or with a status
    condition, and ended out of battle with every member at full HP, every move at full PP and no status,
    the same members as at the start, from RAM; else None (WP7.50). Not after an act in which the whole
    party fainted (``_after_wipe`` speaks of that). A Pokémon Center's nurse and Mom heal this way, and so
    does an item that tops up the only thing that was missing (a Potion on the one hurt member with every
    PP full): that party is fully healed too. Qwen 4 35B's game of Dec 5, 2026: "Answered YES. The text was
    advanced for you (3 boxes), and you can move again." at the Viridian City nurse (T4460), after which the
    model held that healing does not restore PP and fought with Water Gun at 0/25 PP for about 90 turns."""
    if end.mode == BATTLE:
        return None
    before = [m for m in start.party if m.usable]
    after = [m for m in end.party if m.usable]
    if not after or sorted(m.personality for m in before) != sorted(m.personality for m in after):
        return None
    for r in records:
        for f in (r.before, r.after):
            usable = [m for m in f.party if m.usable and not getattr(m, "is_egg", False)]
            if usable and all(m.hp == 0 for m in usable):
                return None
    was = [_full(m) for m in before]
    now = [_full(m) for m in after]
    if None in was or None in now or all(was) or not all(now):
        return None
    # WP7.74: after an item from the bag the sentence names it, so it does not read as a nurse's healing done
    # by the item (Terra T11382: a Max Elixir on the one member whose PP was low)
    have = {s.item_id: (s.name, s.quantity) for pocket in (getattr(start.snapshot, "bag", None) or {}).values()
            for s in pocket}
    left = {s.item_id: s.quantity for pocket in (getattr(end.snapshot, "bag", None) or {}).values() for s in pocket}
    used = [name for iid, (name, n) in have.items() if left.get(iid, 0) < n]
    if used:
        return f"After the {' and '.join(used)} you used, your party is fully healed: HP and PP are full and no " \
               "status conditions are left."
    return HEALED


def _moves_learned(old, new) -> str | None:
    """"learned Water Pulse, forgetting Water Gun" (a move replaced in its slot), "learned Rock Tomb"
    (into a free slot), from the party's move ids before and after the act; None when they are the
    same (WP2.20: a TM taught, also a move learned on a level-up)."""
    before = [m.id for m in old.moves]
    after = [m.id for m in new.moves]
    if before == after:
        return None
    gained = [m for m in new.moves if m.id not in before]
    lost = [m for m in old.moves if m.id not in after]
    if not gained:
        return None
    words = "learned " + " and ".join(m.name for m in gained)
    if lost:
        words += ", forgetting " + " and ".join(m.name for m in lost)
    return words


def _money(facts: Facts | None) -> int:
    """The money at a reading (0 when unknown)."""
    return int(getattr(getattr(facts, "snapshot", None), "money", 0) or 0)


def _after_wipe(records: list[PressRecord], end: Facts) -> list[str]:
    """What is true after the whole party fainted in this act, from RAM only (WP7.34): when the act
    ends out of battle on another map, where the player was taken; when every member's HP is full
    again, that, with the numbers. Empty when no reading of the act had every member fainted. A 12B
    (Dec 1, 2026) read "Bulbasaur HP 2→0/25 (fainted)" after a white-out that had healed it at home,
    and looked for healing for 12 turns."""
    wiped = first = None
    for r in records:
        for f in (r.before, r.after):
            usable = [m for m in f.party if m.usable and not getattr(m, "is_egg", False)]
            if usable and all(m.hp == 0 for m in usable):
                wiped = f
                first = first or f
    if wiped is None or end.mode == BATTLE:
        return []
    out = []
    w, e = wiped.snapshot, end.snapshot
    if (w.map_group, w.map_num) != (e.map_group, e.map_num) and end.location:
        # WP7.91: what the loss cost, from the money at the first reading of this act with the whole party fainted
        # (the game takes it after that, with "RED paid ¥X to the winner." or "... panicked and lost ¥X ...") and
        # at the act's end; nothing when it was taken in an earlier act. Terra lost about ¥212,000 over 24 League
        # white-outs, told only as a "Money a→b" sentence among the HP changes.
        lost = _money(first) - _money(end)
        cost = f", and the loss cost you ¥{lost} of your money" if lost > 0 else ""
        out.append(f"You whited out and were taken to {end.location}{cost}.")
    party = [m for m in end.party if m.usable]
    if party and all(m.hp == m.max_hp for m in party):
        # WP7.74: a white-out heals PP and status too (``HealPlayerParty``); "HP is full again" alone left Terra
        # overwriting 0-PP moves (T9087), and said so again at T12478 and T12894
        full = all(_full(m) for m in party)
        out.append(("Your party is fully healed again (HP and PP are full, no status conditions): " if full
                    else "Your party's HP is full again: ")
                   + ", ".join(f"{shown_member(m)} {m.hp}/{m.max_hp}" for m in party
                               if not getattr(m, "is_egg", False)) + ".")
    return out


NO_EFFECT = "It won't have any effect."
"""The party menu's message for an item that cannot be used on the Pokémon chosen (``gText_WontHaveEffect``)."""


REPLAY_SENTENCE = ("The game replayed earlier moments of your journey (\"Previously on your quest\"); nothing in the "
                   "replay happened now.")
"""Said for an act that met the quest log's replay (WP7.75), in place of its map changes, ground, scene values,
bag and party changes, which were the replay's copy of the save blocks (Terra T14443 to T14447)."""


def _replay_feedback(feedback: str, start: Facts, records: list[PressRecord], end: Facts) -> str | None:
    """The whole result of an act any reading of which was the quest log's replay (``data["replay"]``), or None:
    the presses ("Pressed A"), ``REPLAY_SENTENCE``, and where the player is once the replay is over (WP7.75)."""
    readings = [start] + [f for r in records for f in (r.before, r.after)] + [end]
    if not any((getattr(f, "data", None) or {}).get("replay") for f in readings):
        return None
    # "Chose CONTINUE" on the main menu (WP7.88) is kept as a press is
    head = feedback.split(":", 1)[0] if feedback.startswith(("Pressed ", "Chose ")) else None
    out = (f"{head}. " if head and ":" in feedback else "") + REPLAY_SENTENCE
    if (getattr(end, "data", None) or {}).get("replay"):
        return out + " The replay is still running."
    if not (getattr(end, "data", None) or {}).get("intro") and end.location:
        return out + f" The replay is over: you are in {end.location}" + \
            (", and you can move." if end.mode == OVERWORLD and end.mode_state.idle else ".")
    return out


def _no_effect_sentence(seen: Sequence[str], records: list[PressRecord], start: Facts, end: Facts,
                        item_id: int) -> str | None:
    """"ANTIDOTE was not used: it is still in your bag (x1)." when the act showed ``NO_EFFECT`` and the
    bag holds as many of the item the bag worked on (``gSpecialVar_ItemId``) as when the act began, from
    RAM; else None (WP7.39: after "Chose WARTORTLE: a message appeared." a 12B tried the Antidote on its
    paralysed Wartortle again and again, T951 to 965 and T1016 to 1026)."""
    # what this act brought up: a message left on screen by the act before is not said again on the press
    # that closes it (test_results: A after "It won't have any effect." opens the bag)
    texts = list(seen) + [r.after.mode_state.text for r in records if r.after.mode_state.text]
    if not item_id or not any(NO_EFFECT in t for t in texts):
        return None
    before = [s for pocket in start.snapshot.bag.values() for s in pocket if s.item_id == item_id]
    after = [s for pocket in end.snapshot.bag.values() for s in pocket if s.item_id == item_id]
    have, now = sum(s.quantity for s in before), sum(s.quantity for s in after)
    if not before or have != now:
        return None
    return f"{before[0].name} was not used: it is still in your bag (x{now})."


_MENU_MESSAGE_DETAILS = ("battle_party_menu", "party_submenu")
"""The battle's Pokémon list and its submenu: a message the game prints there and closes back to the
list is a refusal ("WARTORTLE is already\\nin battle!")."""


def _menu_message_sentence(auto_records: list[PressRecord]) -> str | None:
    """'The game said: "WARTORTLE is already in battle!"' when auto-advance closed a message on the
    battle's Pokémon list that went back to the list (SHIFT on the Pokémon already out, one with no
    HP left, one that cannot be switched out); else None. The message is the game's own, as it was on
    screen (WP7.41: the result said only "a message appeared ... and now the Pokémon list is open",
    and a 26B chose the Pokémon in battle again, Gemma T2721 and T2725)."""
    said = []
    for r in auto_records:
        mb, ma = r.before.mode_state, r.after.mode_state
        if mb.mode == BATTLE and ma.mode == BATTLE and kind(mb) == TEXT and mb.text \
                and ma.detail in _MENU_MESSAGE_DETAILS:
            said.append(" ".join(mb.text.split()))
    if not said:
        return None
    return "The game said: " + " ".join(f'"{s}"' for s in said)


_ANYWHERE_OUTSIDE = "only in a town, a city or on a route, not inside a building or a cave"
FIELD_MOVE_RULES = {
    "STRENGTH": "STRENGTH can be used from this menu only while facing a boulder, not while surfing.",
    "CUT": "CUT can be used from this menu on a small tree you face, or on tall grass on your level on your tile or one "
           "of the 8 around it.",
    "ROCK SMASH": "ROCK SMASH can be used from this menu only while facing a cracked rock.",
    "FLASH": "FLASH can be used from this menu only in a dark place that needs it, and not again once it is in use there.",
    "FLY": f"FLY can be used from this menu {_ANYWHERE_OUTSIDE}.",
    "TELEPORT": f"TELEPORT can be used from this menu {_ANYWHERE_OUTSIDE}.",
    "DIG": "DIG can be used from this menu only in a place an Escape Rope also works in.",
    "SURF": "SURF can be used from this menu only while standing on land facing water that can be surfed (not a fast "
            "current), not while surfing.",
    "WATERFALL": "WATERFALL can be used from this menu only while surfing, facing a waterfall right after moving up.",
    "SOFTBOILED": "SOFTBOILED can be used from this menu only while its user has more than a fifth of its max HP.",
    "MILK DRINK": "MILK DRINK can be used from this menu only while its user has more than a fifth of its max HP.",
}
"""What the game checks before a field move chosen on the Pokémon list goes ahead, one sentence per move (WP7.94, item
169), from pret: ``SetUpFieldMove_Strength`` (not surfing, ``OBJ_EVENT_GFX_PUSHABLE_BOULDER`` in front on the player's
level), ``_Cut`` (``OBJ_EVENT_GFX_CUT_TREE`` in front, or a ``TILE_TERRAIN_GRASS`` metatile on the player's elevation in
the 3x3 around the player; Ruin Valley's braille tile left unsaid), ``_RockSmash`` (``OBJ_EVENT_GFX_ROCK_SMASH_ROCK``
in front), ``_Flash`` (``gMapHeader.cave``, the map's ``requires_flash``, and ``FLAG_SYS_FLASH_ACTIVE`` clear), ``_Fly``
and ``_Teleport`` (``Overworld_MapTypeAllowsTeleportAndFly``: route, town, ocean route, city), ``_Dig``
(``CanUseEscapeRopeOnCurrMap``: ``allowEscaping``), ``_Surf`` (not fast water, not surfing, facing surfable water from
elevation 3), ``_Waterfall`` (a waterfall in front, ``IsPlayerSurfingNorth``), ``_SoftBoiled`` (HP above max/5; MILK
DRINK shares it). SWEET SCENT's setup never refuses. The badge an HM needs is the game's own message, which says so."""

FIELD_MOVE_REFUSALS = ("Can't use that here.", "There's nothing to CUT.", "No SURFING here!", "You're already SURFING.",
                       "The current is much too fast!", "Let's enjoy cycling!", "This is in use already.",
                       "Not enough HP")
"""The party menu's messages when a field move's setup function says no (``sFieldMoveCursorCallbacks``' ``msgId``,
``DisplayCantUseSurfMessage``, ``DisplayCantUseFlashMessage``; strings.c), matched at the start."""


def _field_move_sentences(records: list[PressRecord]) -> list[str]:
    """``FIELD_MOVE_RULES``' sentence for each field move the act chose on a Pokémon's submenu (A with the cursor on it,
    by a button or a choose) that the game refused with one of ``FIELD_MOVE_REFUSALS``, once per move (WP7.94, item 169:
    Luna chose STRENGTH in Victory Road 1F facing no boulder, T63406 and T63412, read only "Can't use that here." and
    kept trying)."""
    out: list[str] = []
    for r in records:
        mb, ma = r.before.mode_state, r.after.mode_state
        if r.button != Button.A or mb.detail != "party_submenu":
            continue
        rule = FIELD_MOVE_RULES.get(cursor_label(mb.text) or "")
        said = " ".join((ma.text or "").split())
        if rule and rule not in out and said.startswith(FIELD_MOVE_REFUSALS):
            out.append(rule)
    return out


STAT_ITEM_WAIT = "Task_BattleUse_StatBooster_WaitButton_ReturnToBattle"


def _stat_item_sentence(records: list[PressRecord]) -> str | None:
    """'The game said: "VENUSAUR's accuracy rose!"' when an X item (or Guard Spec., Dire Hit) used from the
    battle's bag showed its effect message, which waits for A or B (``mode._bag``); else None. WP2.27: the
    message had run every settle to the 1800-frame cap, and the next choose of FIGHT read "text is on the
    screen" (the Codex Terra game of Dec 8, 2026, T2522 and T2523)."""
    said: list[str] = []
    for r in records:
        for f in (r.before, r.after):
            ms = f.mode_state
            if ms.text and STAT_ITEM_WAIT in str(ms.debug.get("why", "")):
                line = " ".join(ms.text.split())
                if line not in said:
                    said.append(line)
    if not said:
        return None
    return "The game said: " + " ".join(f'"{s}"' for s in said)


BALL_ESCAPES = ("Oh, no! The POKéMON broke free!", "Aww! It appeared to be caught!", "Aargh! Almost had it!",
                "Shoot! It was so close, too!")
"""What the game prints when a thrown ball does not hold (``sText_PkmnBrokeFree`` and the three after
it in battle_message.c, after 0 to 3 shakes), each on one line."""


def _ball_sentence(seen: Sequence[str], records: list[PressRecord], start: Facts) -> str | None:
    """"The wild Zubat broke free." when the act showed one of ``BALL_ESCAPES``, with the foe's
    species from the battle readings of the act; else None (WP7.41: a throw that failed read only
    "Chose USE and the turn played out. Bag lost Poké Ball x1.", Qwen T2617)."""
    if not any(" ".join(t.split()) in BALL_ESCAPES for t in seen):
        return None
    foe = None
    for f in [start] + [r.before for r in records]:
        battle = getattr(f, "battle", None)
        if battle is not None:
            foe = next((b for b in battle.opponents if not b.absent), foe)
            if foe is not None:
                break
    return f"The wild {foe.species} broke free." if foe is not None else "The Pokémon broke free."


_BALL_FLED = re.compile(r"the battle ended: the wild (.+?) fled(?=[.,;]|$)")


def _fled_after_ball(feedback: str, ball: str) -> tuple[str, str | None]:
    """A ball that did not hold, then the wild Pokémon fled, in the order it happened (WP7.93: "Chose USE: the battle
    ended: the wild Pokémon fled. Bag lost Ultra Ball x1. The wild Entei broke free.", Terra T34775): "Chose USE: the
    wild Entei broke free, then fled: the battle ended. Bag lost Ultra Ball x1." The ball sentence is then not said
    again (None); anything else leaves both as they are."""
    m = _BALL_FLED.search(feedback)
    if m is None or f"The wild {m.group(1)} broke free." != ball:
        return feedback, ball
    return feedback[:m.start()] + f"the wild {m.group(1)} broke free, then fled: the battle ended" + feedback[m.end():], None


_STATUS_CURED = {"sleep": "{name} woke up.", "freeze": "{name} thawed out."}
"""How a status condition that ended is told (``_status_sentences``); any other is "X's <status> was
cured." (paralysis, poison, burn, bad poison)."""


def _status_sentences(old, new) -> list[str]:
    """"Wartortle's paralysis was cured." for each status condition the party member ``old`` had and
    ``new`` (the same member later) has not, from the party's status field (WP7.41: a Parlyz Heal used
    from the bag was told only in the text the game printed). Nothing for a member at 0 HP at the end
    (WP2.27): fainting clears the status field, and "Venusaur HP 20→0/125 (fainted). Venusaur's paralysis
    was cured." had told a faint as a cure."""
    if getattr(new, "hp", None) == 0:
        return []
    name = _display_name(new.species, new.nickname)
    return [_STATUS_CURED.get(s, "{name}'s %s was cured." % s).format(name=name)
            for s in old.status_names if s not in new.status_names]


def _pp_sentences(old, new) -> list[str]:
    """"Venusaur's CUT PP 3→13/30." for each move of the party member whose PP rose in the act, the same
    move in the same slot (WP2.27: an Ether, Max Ether, Elixir or PP Up had been told only as "Bag lost
    Ether x1"). A PP Up that raised the move's maximum gives both ("PP 3/30→8/35"). The caller leaves
    these out when the whole party was healed or whited out: those have their own sentence."""
    name = _display_name(new.species, new.nickname)
    out = []
    for was, now in zip(getattr(old, "moves", ()), getattr(new, "moves", ())):
        if was.id != now.id or not now.id:
            continue
        if now.max_pp is not None and was.max_pp is not None and now.max_pp > was.max_pp:
            out.append(f"{name}'s {now.name} PP {was.pp}/{was.max_pp}→{now.pp}/{now.max_pp}.")
        elif now.pp > was.pp:
            out.append(f"{name}'s {now.name} PP {was.pp}→{now.pp}" + (f"/{now.max_pp}." if now.max_pp else "."))
    return out


def _bag_counts(snap) -> dict[str, int]:
    counts: dict[str, int] = {}
    for pocket in snap.bag.values():
        for stack in pocket:
            counts[stack.name] = counts.get(stack.name, 0) + stack.quantity
    return counts


def frame_fingerprint(facts: Facts, bridge, profile=None) -> str:
    """The stuck detector's fingerprint for these facts and the bridge's current picture; with ``profile``, in the
    overworld, also the tiles of the boulders loaded now (``boulder_tiles``, WP7.76)."""
    boulders = boulder_tiles(bridge, profile) if profile is not None and facts.mode_state.mode == OVERWORLD else ()
    return fingerprint(facts, bridge.frame, boulders=boulders)


def boulder_tiles(bridge, profile) -> tuple[tuple[int, int], ...]:
    """The map tiles of the active boulder objects (``OBJ_EVENT_GFX_PUSHABLE_BOULDER``) in ``gObjectEvents`` now, for
    the fingerprint (WP7.76): right after Luna pushed a boulder on Victory Road 1F the nudge said "You have been in
    this exact situation 3 times recently" (T39356), the boulder's place not being part of the situation."""
    objects = bridge.read_range(profile.symbol("gObjectEvents"), OBJECT_EVENT_SIZE * OBJECT_EVENTS_COUNT)
    out = []
    for k in range(OBJECT_EVENTS_COUNT):
        base = k * OBJECT_EVENT_SIZE
        if objects[base + OBJ_FLAGS0] & 1 and objects[base + OBJ_GRAPHICS_ID] == GFX_BOULDER:
            x, y = struct.unpack_from("<hh", objects, base + OBJ_CURRENT)
            out.append((x - MAP_OFFSET, y - MAP_OFFSET))
    return tuple(sorted(out))
