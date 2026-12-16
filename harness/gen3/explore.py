"""Exploration memory (the ``exploration_map`` help switch) and novelty tokens, read from RAM.

``Explorer`` remembers, per map, what has been on the screen in this trial: the tiles of the
same 15 x 11 window ``tilemap.py`` renders, read at every settled reading (the adapter feeds it
the facts after each press, after each auto-advance press and at each observation), the tiles
the player has stood on, and the exits seen (doors, stairs and entrances, exit mats and side
stairs, and map edges that lead on). An exit learns where it leads only when the player goes
through it, and the exit the player arrives on learns where it came from. Each such record keeps
the map (``G.N``) with the name (``Exit.leads_key``, ``came_key``), which ``places.py`` follows for
``go_to``; a memory saved before WP7.8 has the names only and still loads.
It also remembers the people seen on each map and whether the player has talked to them.
``text(key, x, y)`` turns the memory of the current map into a compact block for the prompt
(about 80 to 165 estimated tokens in Pallet Town, Oak's lab, Route 1 and Viridian City without
the people line, which adds about 25 to 60 there and under 100 anywhere; bounded for any map
by ``MAX_CELLS``, ``MAX_EXITS``, ``MAX_PEOPLE``, ``MAX_OTHER_MAPS`` and ``MAX_OTHER_NAMES``). Nothing here reads
RAM except ``map_size``, ``read_people``, ``read_sign`` and ``WayReader``, and nothing steps the
emulator.

Which exit was used is worked out from the last reading on the old map and the direction pressed
since: standing on an exit mat or side stairs (or a map edge) and pressing its direction, or
pressing into a door (up) or onto stairs or an entrance. A warp that matches none of these (a
script moving the player, a whiteout) marks no exit. On arrival, the exit under the player (or
the door just above, since the game walks the player one step out of a door) learns where the
player came from; crossing a map edge marks the edge tile on both maps.

What is shown (fairness: only what has been on screen):

- A grid of coarse blocks (``BLOCK`` x ``BLOCK`` tiles, aligned to the map's coordinates), one
  symbol per block: ``@`` the player's block, ``o`` a block the player has stood in, ``.`` a
  block of which at least one tile has been on screen, ``?`` a block never on screen. Only the
  bounding box of the blocks that have been on screen is drawn, so the grid never shows how big
  the map is beyond what was seen. A tile counts as seen only if it lies inside the map; the
  window's tiles past the map's edge (the border, or a connected map drawn alongside) are not
  this map's. Maps whose seen area is more than ``MAX_CELLS`` blocks across get larger blocks.
- "Exits seen here": position, kind and what is known: "not used yet", "leads to <place>" (it was
  used), "you came in here from <place>" (the player arrived on it), or "tried, did not open"
  ("tried, did not lead anywhere" for an edge, mat or stairs; see "Tried" below). Map edges count as an
  exit where a walkable tile of this map on its edge has a walkable tile beyond it on screen
  (``tilemap`` makes a tile past the edge walkable only when a map is connected there).
- "Not seen yet": the sides of the map whose edge the screen has never reached ("how far this
  place goes to the north"). That says only that the screen has not shown that side's end; it
  is said for a side exactly when no window has passed the map's edge on that side, which is
  what the player could have seen.
- "Other places you have been", most recent first, each with its exits seen but neither used
  nor arrived through, or "(none)" (``MAX_OTHER_MAPS`` places, ``MAX_OTHER_EXITS`` exits each).
  So the model can recall that the lab had only the one door. Each place also gets a count of
  the people seen there but not talked to ("2 people not talked to"), if any. The places past
  those are named after them, names only, latest first ("; and 8 more: Route 22, Route 1, Pallet
  Town, ...", at most ``MAX_OTHER_NAMES``, then "; the other N are not named here"; WP8.19, WP7.93):
  until Dec 2, 2026 they were only counted ("and 8 more"), and in a 1,006-turn 12B game Pallet Town and Route 1 were
  named on none of about 1,000 prompts, while the next line offers go_to for "any place named
  here".
- "People seen here" (WP7.5): every person, Pokémon or object with a script that has been on
  screen on this map (the ones the text map lists under "On screen:" and that the map's object
  templates give a script), by its ``localId``, so someone who walks around stays one person.
  Each with where it was last seen and whether the player has talked to it ("talked to" /
  "not talked to yet"; "checked" / "not checked yet" for objects), nearest first, at most
  ``MAX_PEOPLE``. People the game has removed (their object flag is set: a Poké Ball taken, a
  rival who left) are left out. "Talked to" means a script for that object started: the player
  pressed A at it (also across a counter), or a trainer saw the player and came over. The signal
  is ``gSelectedObjectEvent`` and ``gSpecialVar_LastTalked`` (see ``read_people``); bumping into
  someone, pressing A at a wall or a sign, and people a map script walks up to the player (Oak in
  the grass, the old man in Viridian City) do not count. A conversation already running in a
  loaded state does not count either. The first talk with each gives the novelty token
  ``talked:G.N:local id``.

Tried (WP7.9). An exit is marked tried when, at a reading, the player stands on the same tile as
at the reading before, faces the exit (the door or stairs ahead; the mat, side stairs or map edge
underfoot with its direction) and either pressed that way or a field text box is up: the press was
stopped, or a message stopped the player at the exit. In Viridian City a step onto the tile below
the closed door starts a message and the game walks the player two tiles back; the reading with
the message up marks the door. A tried exit is no longer offered as not tried; using it later
turns its line into "leads to". The mark says only what happened, never why.

Signs (WP7.9). "Signs read here": each sign whose text the player has read on this map, by the
sign's tile, with the start of its text over the boxes it took (about ``SIGN_CHARS`` characters),
nearest first, at most ``MAX_SIGNS`` (``read_sign``: the game's signpost mark and the tile the
player faces). A sign is recorded the first time it is read; reading it again changes nothing.
A box that scrolled up a line (0xFA, every Gym sign) shows the line before it again; its boxes are
joined line by line with that line once (``_sign_boxes``, WP7.46: the Pewter Gym sign had been kept as
"PEWTER CITY POKéMON GYM LEADER: BROCK LEADER: BROCK The..."), and such a text kept before is repaired on
load (``_undoubled``).
Signs are never offered as not tried.

Trainers (WP7.9). A person whose script starts with the ``trainerbattle`` command is a trainer;
the trainer id is the command's argument, read the way ``GetTrainerFlagFromScriptPointer`` reads
it, and the trainer is beaten when ``TRAINER_FLAGS_START`` + id is set (``read_people``). A beaten
trainer is shown as "trainer, already beaten" instead of "talked to" and is never offered as not
talked to. Nothing is said of a trainer not yet beaten.

Trainers named (WP7.44). A trainer is now an object whose script battles on its main path within its
first commands (``trainers.script_trainer``: a gym leader's ``famechecker``, a ``lock`` and
``faceplayer``, checks and a ``call`` come first), so Brock, Misty, the Cerulean and Route 24 Rocket
grunts and Mt. Moon's Miguel are trainers too. Once a trainer has been battled (a reading in a trainer
battle against its trainer id, ``gTrainerBattleOpponent_A``) or is beaten (its flag), it carries the
name the battle text gives it (``Person.name``: "LEADER BROCK", ``trainers.trainer_name``) and is
shown as ``LEADER BROCK (young man) (6,5) trainer, already beaten, said "..."`` (``Person.who``); a
trainer battled and not beaten is "trainer, not beaten yet". A trainer not battled yet is shown as
anyone else ("not talked to yet", "talked to") and stays in the untried list: nothing calls it a
trainer. The user's decision of Dec 3, 2026: a trainer is called a trainer and named only once a battle
with them has started, which is when the game first prints the name ("LEADER BROCK would like to
battle!"), and a trainer already beaten counts as battled; the model is never told what it has not yet
discovered in the game. Accepted exception: a gym's trainers beaten by the leader's script
(``set_gym_trainers``, CAMPER LIAM in Pewter Gym) are named and "already beaten" although the player
never fought them: their flags say beaten, which is what the game's own state holds.

Ways from here (WP7.9). ``text`` and ``untried_text`` take ``ways``, the planner's walks from the
player's tile over the whole current map (``WayReader.read``, ``pathfind.Distances``: the same
rules as ``walk_to``, which know tiles never on screen). With it, and only for the current map,
every exit listed gets its mark (WP7.11; before, only a long or missing walk was marked, and the
number vanished when it was short: T2058 to 2095 showed "123 steps" for an exit mat and nothing at
60 or 12): "no way found from here", or "N steps from here to (x,y)", the tile it is used from
(the tile below a door, the mat itself, the nearest tile of a map edge that a walk stands on),
counted as the feedback counts a walk (the press through a door, stairs or mat is not a step), or
"you stand at (x,y)"; an exit not used yet adds the press that uses it ("then walk UP into it",
"then step DOWN onto it", "then UP crosses it"; a mat's line already says its press). A person
or thing not talked to or checked keeps the WP7.9 rule: "no way found from here", or "N steps
from here" when the walk is long (``LONG_WAY_RATIO`` times the straight distance and
``LONG_WAY_EXTRA`` steps more). ``untried_text`` then names only what has a walk to it, nearest by
the walk's length, every exit with its steps, and counts the rest ("1 more cannot be reached from
where you are"). Since WP7.42 a side whose end no walk from here brings on screen (``_sides_in_view``)
is "Not seen yet: how far this place goes to the north and west, and to the east (beyond anything a walk
reaches here)." in ``text`` (WP7.95, item 171: "(no way found from here)" until then, beside exits with step counts,
which two coaches read as a contradiction on Route 23) and is left out of ``untried_text``'s sides sentence. The
adapter builds both versions; the
core shows the marked one only under the ``pathfinder`` switch (with it off, the texts are the
ones without ``ways``). Nothing says why there is no way or what would open one.

Doors used again and again (WP7.12). Each exit counts the passes through it, either way
(``Exit.uses``: each departure through it and each arrival on it), and keeps the acts of those
within the last ``REPEAT_WINDOW`` acts (``Exit.passes``). The adapter calls ``begin_act`` once
per ``act``, so the clock is the number of acts played (one per played turn; a skipped turn plays
nothing). The explored text's exit line ends in ", used N times" from ``TIMES_SHOWN_FROM`` uses, and
a person's or thing's in "talked to N times" / "checked N times". The executor's way-back note
(``actions.py``, "Notes on the map") reads the same counts: the note is given while the exit
arrived through has at most ``WAY_BACK_USES`` uses, and from the ``REPEAT_PASSES``-th pass within
``REPEAT_WINDOW`` acts it becomes a plain count ("You have gone through the door between X and Y 6
times in the last 9 turns."; it named one end only until WP7.19). Met in a Gemma 4 12B run (Nov 29, 2026): the model went in
and out of Oak's lab about 30 times in 125 turns, each time told "UP goes back in", and followed
it; replayed, 83 of the run's 92 way-back notes become the count and 2 are dropped. Twenty acts
because the pattern was a pass every one to four turns, while a visit to a building (in, talk,
out) is two passes; a third pass within twenty turns is going back and forth, or coming back for
something, and the count only says what happened.

The same text again (WP7.12). Each conversation (check) with a person or thing counts
(``Person.talks``), and the field text shown while its script runs is compared with the previous
conversation's (``Person.same``: how many in a row showed the same). ``talks_done`` lists the
conversations that ended since ``begin_act``; the adapter adds "The item ball at (8,4) showed the
same text as the last 3 times." ("said the same" for a person) when more than ``SAME_TEXT_TIMES``
in a row did (in the same run the model pressed A at one of Oak's Poké Balls eight turns running).

Signs read again (WP7.21). Each reading of a sign (from its first box on screen to the first reading
without it) is counted per sign (``MapMemory.sign_reads``, under the tile its text is kept by; the
other half of a two-tile sign counts with it), and its text over all its boxes is compared with
the reading before (``SignReads.same``). ``signs_done`` lists the readings that ended since
``begin_act``, and ``same_sign_note`` gives "The sign at (4,7) showed the same text as the last 2
times you read it ("RED's house")." when more than ``SAME_SIGN_TIMES`` in a row did (naming the
tile read, since WP7.42; it named the tile the text is kept by, and on Route 4 a reading at (11,5) of the
Pokémon Center's two-tile sign was told "The sign at (10,5) ..."; "Signs read here" lists such a sign
with both tiles, "(10..11,5)"). In a Gemma 4
E4B run (Nov 30, 2026) the model read the sign "RED's house" about 39 times, each time with the
same feedback, and sent ``walk_to [4,7]`` at it 38 times. A reading still on screen when a state
is loaded is not counted.

Tiles looked at (WP7.28). A tile that can be looked at with A (a bookshelf, a PC, a TV:
``TileMap.looks``, WP7.14) is counted each time a field text box comes up while the player stands
still facing it and no sign or person is being read (``MapMemory.looks``: the count and the start
of the first box, ``LookReads``; in the sidecar as ``looks`` only when not empty; a merge keeps the
higher count). The goal notes (``spots.py``) say it: "you have looked at it 15 times, it said
"It's crammed full of POKéMON books."". In the Nov 30 Gemma 4 26B run the model pressed A at one
of Oak's bookshelves 13 times in 15 turns, with nothing counting it as people and signs are counted.

Unread signs and other places (WP7.12). Signs seen on screen that a side reads are kept
(``MapMemory.sign_tiles``, with the script of each tile's bg event, so that the tiles of one sign
count once and two signs side by side twice) and ``untried_text`` names
those not read ("The sign at (9,11) has not been read."). When no exit, person or thing of the
current place is named there (an unread sign or an unseen side is not enough), it adds the other
places the player has been that still have something not tried, nearest first by the exits to
go through over the ways used (``places.PlaceGuide.hops_from``), then the latest visited, at most
``MAX_ELSEWHERE``: "Elsewhere, nearest first: in Pallet Town (through 1 exit): 1 person not talked
to, the north and south not seen; in Rival's House (through 2 exits): 1 thing not checked." Five of
the twelve area notices of the same run fired inside the lab with an empty list while the town
outside had a person and two sides left. ``where_else`` says what the memory holds at a tile of
another place, for a ``walk_to`` that leaves the current one (``actions.py``, "Walking").
Since WP7.50 that list and the "Other places you have been" line leave out what no walk of the
latest visit there reached (``_reach_of``: ``MapMemory.reach``, and of a place of several parts
``reach_earlier``): an exit none of whose tiles it is used from was reached, a person or thing with
no reached tile beside it or two away in a straight line (across a counter), a sign with none beside
it, and a side no reached tile brings into view; a place, or a part, with no reach known is counted
as before. In Qwen 4 35B's game of Dec 5, 2026 "in Route 2 (north part) (through 2 exits): 1 exit
not tried, 1 sign not read" (Diglett's Cave and its sign, behind a Cut tree) and "Route 2 (south
part): 2 things not checked" (item balls behind trees) sent the model back for them for about 90
turns while Route 2's own text said "no way found from here".
Since WP7.55, when the parts of a place follow the objects standing there (``parts.py``, "Objects"),
the other parts of the place the player is in count as places too: the list names their sides not
seen that no walk from here brings into view ("in Cerulean City (east part) (through 2 exits): the
south and east not seen"), the "Not seen yet" line says which part shows such a side ("(beyond anything a
walk reaches here; from the east part they come into view: the east part is 2 exits away by ways you have
used)"), and the target's class 4 may name one ("Nothing left here. In Cerulean City (east part) (2
exits away, first through the door at (30,11), ...): the south side has not been seen."; its identity
is then the current map, ``_Finder._other_parts_rank``). A part the ways used reach but no reading of
the latest visit did (always so for another part of the current place) is judged on its own ground,
which is all mutually walkable (``_Finder._left_in``). In Qwen 4 35B's game of Dec 6, 2026 the town and
its back yard, past House 2, were one part, and the target named a dead end of Route 4 for hundreds of
turns while the way south was open.

On the text map (WP7.13). ``map_notes`` gives what the memory knows of the tiles and people of the
current map in the words of the text map's memory rendering (``tilemap.render(tm, notes)``, the
adapter's ``map_memory_text``): each door, stairs or exit mat with where it leads and how often it was
used ("to your house 1F, used 11 times"), or "not entered yet" / "not used yet" / "tried, did not
open"; each sign with its text cut near ``MAP_SIGN_CHARS`` characters, or "not read yet"; each person
or thing with its speaker's label and first box, or whether it was talked to or checked. The plain
text map holds none of this (it shows the screen only).

The exploration target (WP7.13; replaced by the second version below, the stop rule kept). ``target``
named the nearest tile, by the planner's walk, of ground
seen and never walked: a tile on screen once, reachable, in a block of the explored grid marked "."
(seen) rather than "o" (stood in), or a tile of a map edge that leads on, not used and never stood on
(added because the block rule alone never led to Pallet Town's way north: the player standing at
(10,4) marks the block of the north edge walked; with it a walker that follows only the line reaches
Oak's scene at the north edge in 9 walks from the left-the-house checkpoints of the three Gemma
runs). A tile where a step started a message by itself (``MapMemory.stops``: Oak's "Hey! Don't go
away yet!" in the lab) is avoided for ``STOP_ACTS`` acts: no tile is named that a shortest walk
could reach over it, since ``walk_to`` would take that walk and be turned back again. When the
current place has none, the nearest other place (by exits over the ways used) with such ground the
planner once reached there (``MapMemory.reach``) is named instead, with a tile near the exit that
leads back. The line is ``Target.text``; it is a help of its own (a switch in the core), since one
coordinate answers "where to go".

The exploration target, second version (WP7.17). Met in the 19:27 Gemma 4 12B run of Nov 29, 2026: the
first line was shown on 159 turns and followed on 9. Its tile changed on 98 of them (43 times it was
1 or 2 steps away), it named a pocket at (5,3) for 74 turns after the player had stood at (3,3) (the
5 x 5 blocks were aligned to multiples of 5: (3,3) and (5,3) are in different blocks), it never named
the way on (Pallet Town's north edge was never on screen with the tile past it, so no exit existed),
and inside a building it said only "ground not walked near (20,9)" of the town. Once the north edge
came on screen, its exit line with a tile and steps was followed on the next turn. Now, in this
order, each only when the planner (``ways``) finds a walk to it and its shortest walk crosses no
recent stop:

1. A way out not used: an exit group of the current place seen and neither used, arrived through nor
   tried, map edges before doors, stairs and mats, nearest by walk, in the words of the exit list
   ("A way out of here you have not used: the north edge at x=12..13, 4 steps from here to (12,0)
   (north of you), then UP crosses it."). ``Target.tile`` is the tile it is used from, ``Target.press``
   the press. (Every line says which way its tile lies, "(north-east of you)", since WP7.23.)
2. A side not seen: the ground of the map not seen (the map's size is the layout's) beyond the seen
   tiles of its row or column, each tile given to the nearest side, plus the tiles one step past the
   map's edge (``MapMemory.rim``) not yet on screen beside an edge tile the planner reaches (an exit
   on an edge is known only once the tile past it was seen). The side with the most such tiles
   first (ranked otherwise since WP7.18, below); of the seen tiles ``TARGET_MIN_STEPS`` or more away whose screen (15 x 11, as ``tilemap``
   reads) would show at least ``MIN_GAIN`` of it (a rim tile counts ``MIN_GAIN``; all of it when it
   weighs less, since WP7.56: ``_Window.least``), those showing at
   least half as much as the best, the nearest ("The north side of this place has not been seen:
   (10,4), 8 steps from here (north of you), brings more of it into view.").
3. Ground seen and never walked: tiles further than ``WALKED_NEAR`` (2) from every tile stood on (the
   old 5 x 5 block, centred on the player's tiles instead of aligned to multiples of 5), in patches of
   ``MIN_PATCH`` (12) or more side by side; in the nearest patch, the nearest tile that covers at least
   half as much of it as the best tile, ``TARGET_MIN_STEPS`` (3) or more away ("Ground you have not
   walked: (10,10), 6 steps from here (east of you)."). Twelve because with five the walker spent
   most of its acts on the corners of small rooms.
4. Elsewhere: the nearest other place (by exits over the ways used) that still has one of 1 to 3 among
   the tiles the planner once reached there (``MapMemory.reach``), named by the exit of the current
   place to go through, with its tile, steps and press ("Nothing left here. In Pallet Town (through
   the exit mat at (6,12), 3 steps from here (south of you), then press DOWN): the north side has not
   been seen.").

A target given is kept (``Explorer.held``, per map, saved under ``exploration["targets"]``) with its
walk counted again each time, until the player stands on it or beside it (a side or ground), what it
named is gone (the exit used or tried, the side seen, the ground walked), there is no walk to it any
more, a better class appears (1 beats 2 beats 3 beats 4), or it has been given in ``TARGET_ACTS`` acts
(acts gone by until WP7.18). A target ended by no walk or by the acts is not offered again for ``DONE_ACTS`` acts
(``targets_done``: the exit, the side, ground within ``DONE_RADIUS`` tiles, or the other place). A
target reached is not marked: what it named is then walked, seen or used anyway, and marking it would
stop the next step along the same side. A memory saved before has no ``held``, ``targets_done`` or
``rim``; the rim is then rebuilt from the sides in ``edges`` (the tiles past each seen edge tile).
Nothing comes from the story: only the memory, the layout's size and the planner.

When a target ends, third version (WP7.18). Met in the 22:13 Gemma 4 12B run of Nov 29, 2026: on
turns 59 to 89 the line skipped Pallet Town's north edge, the one way out not used, which the exit
list of the same prompt gave with its steps; on turns 158 to 180 it named the south side of Route 1,
behind the player, while the walk to it grew from 17 to 35 steps. Causes, found by replaying the run:
the edge, given in 5 acts before Oak's scene, timed out on the first turn back from the lab because
``TARGET_ACTS`` counted every act gone by (21 in the lab) and was then set aside for ``DONE_ACTS``;
Oak's stop at (13,1) closed it until act 67 although its message had carried the player into the
lab; and on Route 1 the north side timed out over 20 acts of battles, was set aside although the
player had been seeing more of it, and the south came next by size. Now:

- Only the acts a target is given in count toward ``TARGET_ACTS`` (``_Held.shown``): not acts in
  another place, not battles. A way out that times out is set aside only when another way out is
  left; else it is given again, counted anew.
- A target that only a recent stop closes ends without being set aside (``stopped``): the stop keeps
  it out while it lasts. A stop is forgotten when its message ended with the game taking the player
  to another place (no direction pressed, a text box up at the last reading there:
  ``_forget_carried``; for a memory saved before, a map change in the stop's act through no exit of
  the place), or when the player stands on its tile with no text box up (its scene let the player
  stay: the rival's battle in the lab). A stop that walks the player back ("Don't go away yet!") is
  recorded again each time and kept.
- Sides are ranked (``_sides_by_size``): sides whose edge the player has crossed (used or arrived
  through) last; then sides with tiles past an edge the planner reaches not seen yet (the way on can
  only be there); then by size. A side with only tiles 2 steps away is still named with one of them.
- A side or ground target whose walk grew on ``AWAY_ACTS`` acts in a row it was given in, to
  ``AWAY_STEPS`` past its shortest on this visit, ends as walked away from (``away``). A side that
  times out or is walked away from is not set aside while the player has seen further toward it
  since it was first given (``_front``): a new tile of the same side is named from where the player
  is. Replayed over the 22:13 run, every turn in Pallet Town of 59 to 89 names the north edge and
  every turn off the battle screen of 158 to 180 names the north of Route 1.

Stops that hold (WP7.19). Met in the 23:13 Gemma 4 12B run of Nov 29, 2026: in Viridian City before the
Pokédex the old man's "I absolutely forbid you from going through here!" stops every step onto (22,11)
and the game walks the player back. The target avoided it for ``STOP_ACTS``, but the people and exit
lists and the untried text of notices still offered "The old man at (34,11) (41 steps from here)" and
"the sign at (32,10) (37 steps from here)", and the model's walks there on turns 368, 418 and 424 were
each stopped; 30 acts after the last one the north came back as the target. Now:

- Each stop keeps (``MapMemory.stop_info``, ``StopInfo``) the start of the message it showed, how many
  times in a row the tile showed that message, and what lies past it. A stop met ``FIRM_STOP_TIMES``
  times with the same message does not lapse; like any stop it is forgotten when the player stands free
  on its tile or its scene carried the player away (WP7.18), and every stop was forgotten when the story
  moved on: the adapter hands ``update`` the progress tokens of the flags set, the story vars and the
  milestones, and a change (an item taken, a trainer beaten, a scene played) cleared them all, since the
  scripts that stopped the player may differ then. Since WP7.54 only a stop nothing readable decides is
  forgotten so; the others go when their own flags and vars change (the second version, below).
- With the stops in force on the current map closed (``_StopWays``; also closed: the tiles where the
  memory last saw a person or thing, since the planner knows only the people near the screen, and from
  further away it walked through the old man lying at (21,11) beside his stop), the lists of ``text``
  and ``untried_text`` use the walk that avoids them, and say nothing of the stop. What only a walk over
  a stop reaches is not offered: its line says ``the way there was stopped at (22,11) by "I absolutely
  forbid you from going through here!" (2 times, last 40 turns ago)`` (then "... at (22,11) too"), and
  the untried text counts it ("The way to 1 person and 1 sign not tried yet was stopped at (22,11) by
  ..."). The tiles found past each stop (``StopInfo.behind``) are added at every reading and kept: from
  the east of the city the planner, seeing no item ball at (17,5) nor tree at (18,5), found a way
  round through the north-west that does not exist. A tile the player stands on is never past a stop.
- The target offers no tile past a stop in force, nor one whose shortest walk could cross one (as
  before), and for another place (class 4, and the "Elsewhere" of the untried text, and the counts of
  "Other places") the tiles found past a stop there are left out of what the planner reached.

Stops that hold, second version (WP7.54). "Every stop is forgotten when the story moves on" forgot too
much: in the Qwen 4 35B game of Dec 6, 2026, Daisy handing over the Town Map in Pallet Town at turn 5240
erased Route 23's Cascade Badge guard row and the locked Viridian Gym door's stop, and both came back as
targets (and as a goal-menu candidate the model took at turn 5301). The user's decision: a stop is
forgotten only when a flag or var that decides it changes. The adapter hands ``update`` a ``watch``
(``stopwatch``): for a stop's tile, the values of its coord events' trigger vars and of every flag and
var their scripts read, and whether one of those events fires now. ``MapMemory.stop_watch`` keeps the
values, taken when the stop is met and again at each reading of the act it was met in (its own scene may
set them: the guard who recognises the badge sets his scene var after his message); from the next act
on, a stop whose values differ, or whose event no longer fires, is forgotten. A stop no coord event at
its tile fires for when met, or whose script decides on something else (the bag, the money, a temporary
var a map script set; ``stopwatch`` says which), is forgotten on any story change, as before (its entry
is None). A memory saved before has no values: they are taken at the first reading, so its stops are kept
from then on unless what decides them changes. Without ``watch`` (no reader) the old rule holds for all.

A guard's row, and the guard (WP7.57). The Saffron gates' guards run one script per trigger tile, so their rows
were one tile each (``tilemap.coord_row`` now joins neighbouring events of one scene), and the tile met twice was
firm while its neighbours lapsed: walks and every list went round through the next tile (Route 6's north
entrance, Dec 6, 2026). A row is met as often as its most met tile; a memory kept before gets its rows at the first
reading of the map, for stops whose event fires now (``_whole_rows``). The person whose words a stop's message is
(``update``'s ``speaker``: the object its scene turned, or the person on screen the scene turned the player to,
``_stop_speaker``) is counted as talked to, with the first box as the quote (``_stop_said``): a coord event's script
sets no talking signal, so the policeman who said "the road's closed" four times stayed "not talked to yet".

Elsewhere, second version (WP7.19). Class 4 named the nearest other place first; now a place with a
way out not used comes before any place with only a side not seen or ground not walked, and among
those of one kind the nearest (then the latest visited).

A target kept until something as good replaces it (WP7.22). Met in the Gemma 4 26B-A4B run of Nov 30,
2026, 04:56, which never left Pallet Town: "The north side of this place has not been seen" was
given on Pallet Town turns 83 to 172, timed out (25 acts given, not followed) and was set aside, and
"Ground you have not walked: (20,10)" was given for the rest of the run although the north (and the
way to Oak's scene) was still not seen; in Oak's lab "Nothing left here. In Pallet Town ...: the north
side has not been seen." timed out at turn 121 and "In Rival's House ...: ground not walked near (9,8)"
was given until turn 181. A model that ignores a target does not make it a worse one. Now:

- A target that times out (``TARGET_ACTS``) is set aside only when another target of the same or a
  better class is left without it (as WP7.18 did for a way out alone); otherwise it stays and is
  picked again from where the player is, counted anew. For another place (class 4) "as good" means
  another place with something of the same or a better kind (``_Pick.left``: a way out not used,
  then a side not seen, then ground not walked); since WP7.37, with the same kind, no more exits away.
  The other ends (reached, gone, no walk, stopped, walked away from) are as before.
- A side not seen may be named from a tile nearer than ``TARGET_MIN_STEPS`` (1 step or more) when
  its screen shows tiles past the map's edge not seen yet, the only place a way on can be; other
  tiles still need ``TARGET_MIN_STEPS``, and of all those that show at least half as much as the
  best, the nearest is named (then the one showing most). At (12,6) on turn 124 the line named
  (11,4), 3 steps, because no tile under 3 steps counted; (12,4), 2 steps, shows the tiles past the
  north edge, and with them the way out at x=12..13 that takes over as class 1. The cost: in houses
  the floor reaches the map's edges, so the tiles past them count too, and a walker following only
  the line from the rival battle with no memory takes 27 acts to Route 1 instead of 22 (more 1- and
  2-step sides indoors). Since such a tile can be beside the player, a side target is reached only
  when the player stands on it or its screen has nothing of the side left to show (not merely
  beside it).

A side target that follows the player (WP7.23). Met in the Qwen 3.6 35B-A3B run of Nov 30, 2026, 07:03:
on Route 1 "The north side of this place has not been seen: (12,25)" was given on turns 72 to 121, on
the last with the player at (17,22), north of it. What (12,25) still showed was 9 tiles of trees to
the west (given to the north side because their columns were seen only further down); the rows to the
north were on no screen it named, and only a tile stood on ended a side (WP7.22). On turns 140 to 142
the model jumped the ledges south, the walk to the north grew on 3 acts (5, 29, 34 steps), it ended as
walked away from and was set aside for ``DONE_ACTS``, and the west side (trees, nothing past the map's
edge) was named until the player left. Now:

- A side target whose tile the player has gone past toward its side (north of it for the north side,
  and so on) ends without being set aside (``passed``) when that side picked from where the player is
  now names another tile; the next one is picked from here as usual (``_Finder.passed``). Picked again
  from (17,22): (10,20), the gap in the ledge row the way north goes through.
- A side walked away from (``away``) is set aside only when a way out, or another side that ranks as
  well on the first two keys of ``_sides_by_size`` (edge not crossed, tiles past an edge not seen), is
  left (``_Finder.as_good_side``); otherwise it is picked again from where the player is. Replayed from
  turn 142, the north is named on every turn below the ledges (logged: the west).
- The side, way-out and "Nothing left here" lines say which way their tile lies, as the ground line did
  ("(north-west of you)", ``_of_you``).

Rooms, sides that lead nowhere, and places with more left (WP7.24). Met in the third run of the same
Qwen chain (Nov 30, 2026, 09:37): in the Viridian Pokémon Center, 15 tiles wide and seen from x=7 (the
window x0..14, the whole width), "The east side of this place has not been seen: (8,8)" and "Not seen
yet: how far this place goes to the west and east" (turns 476 to 478, one of them the nurse's YES/NO):
the floor reaches the edges and the tiles past them had never been on screen. From Oak's lab and the
house the line named ground in Rival's House or upstairs on 23 turns while Route 1's north had not been
seen; on Route 1 the east (7 tiles, nothing past the edge) was held from the run before over the north.
Now:

- ``MapMemory.closed`` holds the sides where no other map connects (``TileMap.closed``, from
  ``gMapConnectionFlags``). Such a side is known (``edges``) once the map's last row or column there was
  on screen, and the tiles past it are no ground to see (``_unseen_sides``). A room has all four
  (``MapMemory.indoors``).
- A held side yields to a side whose first two keys of ``_sides_by_size`` are better (it may lead on and
  the held one may not), and a side that times out is set aside only when a way out or a side that ranks
  as well is left, as for one walked away from (WP7.23).
- Elsewhere: places with a way out not used first (WP7.19), then a side not seen, then ground, then the
  nearest; a held place yields to one with a better kind of thing left (since WP7.37 also to one with
  the same kind fewer exits away); ground in another room is not offered (its every tile was on screen:
  walking there shows nothing new).
- The adapter shows the line only while the player is free to walk; otherwise ``target(count=False)``
  makes it for the log without counting the act (``_Finder.keep``'s ``TARGET_ACTS``).

An edge gives way only to an edge (WP7.25). Met in the Qwen 3.5 9B run of Nov 30, 2026, 13:24: in
Pallet Town the north edge was given on turns 13 to 15 and 147 to 168 (on 152 one step away), timed
out, and was set aside for the Rival's House door (15,7), given on turns 169 to 200, since "another way
out is left" (WP7.18) counted a door. Within class 1 edges come before doors, so a held map edge that
times out is set aside only when another unused edge is left (``_Finder.as_good``'s ``edge``); a door,
stairs or mat gives way to any other way out, and a held one yields at once to an unused edge.
Replayed from the turn-150 checkpoint, turns 151 to 200 name the north edge on all 50 (logged: 18).

A side seen but for a part of it (WP7.31). Met in the two Gemma 4 12B games of Dec 1, 2026 (11:22 and
12:34, the same seed): after the player had crossed Pallet Town's north edge into Route 1 and come back,
"The north side of this place has not been seen: (15,2)" was given on 105 town prompts of turns 126 to
300 of the first (at turn 126 with the player standing on the edge), and "Nothing left here. In Pallet
Town (...): the north side has not been seen." on 35 more indoors; what was left of the north was 15
tiles of the two top corners, 17 of the 24 tiles past the edge having been on screen. In the second,
"The south side ... (10,15)" for the 2 tiles past the bottom edge at x=2..3, with the bottom row seen
whole. The sentence was false, and a side (class 2) outranks another place (class 4), so the corners
hid Route 1's north. Now a side whose edge line was mostly on screen (``_edge_seen``: more than half of
the map's last row or column there seen, each with the tile just past it where another map may
connect) is not a side not seen: its tiles left are named last, after every other class, as "Part of the north side of this
place has not been seen: (15,2), ...", and another place with only such a part left has nothing left
for class 4. Decided from what was on screen only: corners are named when nothing else is left, never
judged empty. (The "Not seen yet: how far this place goes ..." line of ``text`` is another question,
answered by any view past the edge, and is unchanged.)

Only ground a walk reaches, and a held side nearer from here (WP7.36). Met in the Gemma 4 12B run of
Dec 2, 2026 (``runs/20261202-180958_*``, the local 12B's first game past the Boulder Badge). On Route 3
"The north side of this place has not been seen: (11,5)" was given on 82 prompts of turns 553 to 715,
up to 74 steps west: what its screen still showed of the north was the trees of the north-west corner,
while the north's ground the planner reaches, the way to Route 4 at x=68..75, was about 10 steps from
the player at turn 712 (the model found it by itself at 721). In Mt. Moon B2F, in a pocket whose only
way out is the ladder it came down, the line named the east and then the west side on turns 804 to 854
while none of the 1,034 tiles of the four sides could be walked to. Now:

- A map tile not seen counts for a side only when the planner reaches it (``_unseen_sides``; the
  planner reads the whole map, seen or not, as the "no way found from here" marks do). The tiles past
  an edge counted only where the edge tile is reached already. A place whose unseen ground no walk
  reaches has no side to see, and the line goes on to ground not walked, then elsewhere: in the pocket,
  "Nothing left here. In 1F (2 exits away, first through the stairs or entrance at (17,31), ...".
- A held side (classes 2 and 5) gives way to the same side picked from where the player is
  (``_Finder.side(of=...)``) when that walk is at most half the walk to the held tile and
  ``NEARER_STEPS`` shorter, while the walk to the held tile has not grown since the last act it was
  given in (walking away from it is ``AWAY_ACTS``'s business).

Replayed over turns 501 to 854 (the 350 logged lines and feedbacks of turns 501 to 850 reproduced on
the old code first), the Route 3 lines of turns 519 to 722 have a median walk of 8 steps (logged 40)
and none names (11,5) (logged 82); after turn 800 no line in B2F names a side (logged 46 of 46 shown). The walkers of the
earlier packages' tests reach their places in as many acts or one fewer (the fresh walker from the
lab after the rival battle needs 24 acts to Route 1, one more).

Another place ranked as ``elsewhere`` ranks it (WP7.37). Met in the Gemma 4 12B run of Dec 2, 2026,
20:10 (``runs/20261202-201027_*``), in the part of Mt. Moon B1F whose two exits were both used (the
stairs (43,21) to 1F, and (26,36) to the closed pocket of B2F, whose own unused stairs no walk reached):
"Nothing left here. In 1F (...): the stairs or entrance at (19,14) has not been used." was given for 25
acts, timed out, and was set aside for 30 behind "In Pewter City (4 exits away, first through the stairs
or entrance at (43,21), ...): the door at (25,4) has not been used.", a way back that passes 1F's unused
stairs, on 139 prompts of turns 1200 to 1710: "as good" (WP7.22) compared only the kind of what each
place had left, while ``elsewhere`` orders places by kind, then exits away. From where those stairs
arrive on 1F the planner walks 31 steps to (19,14), and a part of B1F not seen before lies through it.
Now:

- A place that times out is set aside only for another that ranks as well by ``elsewhere``'s first two
  keys (``_Finder.left_rank``: the kind of what it has left, the exits from here to it): of the same
  kind, no more exits away, or of a better kind (``_Finder.as_good``'s ``left``).
- A held place yields to one that ranks better by those keys, not only by kind, and a place set aside
  (``targets_done``) that ranks better than the held one and has a walk toward it is given again at
  once (``_Finder.aside_better``): one set aside by the older rule, or that has come to rank better
  since, would otherwise stay out for ``DONE_ACTS`` behind a worse one.

Replayed from the run's turn-1650 checkpoint (its 55 logged lines of turns 1651 to 1705 reproduced on the
old code first), every line shown names 1F (logged: 18 named Pewter City); the resumed run's turns 1706
to 1723 name 1F on all 14 lines shown (logged: Pewter City on all 14).

Another place ranked by its exits, a kind down counting as more exits (WP7.38). Met in the same game
resumed on that code (``runs/20261203-005427_*``): from Mt. Moon B1F (the part with the stairs (43,21)
and (26,36), both used) and the B2F pocket below it (one ladder, used; 74 presses out of every edge of
the pocket met a wall), "Nothing left here. In Pewter City (4 exits away, ...): the door at (25,4) has
not been used." (5 from B2F) was given on 332 of the 465 prompts with a line of turns 1751 to 2400. It
was true that nothing was left there, but 1F, 1 and 2 exits away, still had its west and south sides
not seen, and a way out not used came first however far: ``elsewhere`` ranked the kind before the
exits. Followed from the turn-2350 save, 1F's sides lead to stairs (5,6) not seen before, a part of
B1F not seen before, and its stairs (22,18) down to the stairs (25,21) of B2F that no walk from the
pocket reached. Now ``_place_rank``: the exits away plus ``KIND_EXITS`` (2) for each kind down from a
way out (a side 2, ground 4), then the exits, then the kind; so a side not seen comes first from 2 exits
nearer, ground from 4 (since Dec 5, 2026, the user's decision: a tie goes to the nearer place; until
then the kind broke it, so 3 and 5). ``left_rank``, ``as_good`` and ``aside_better`` use the same rank. Ranking by
exits alone was measured and not kept: it breaks the WP7.24 and WP7.31 cases (a nearer room or town
corner before Route 1's north). Replayed over turns 1751 to 2400 (all 465 logged lines and 650
feedbacks reproduced on the old code first), no Mt. Moon line names Pewter City (logged 332) and the
B1F and B2F lines name 1F's sides; the Route 4 Pokémon Center's 6 lines still name Pewter City (3
exits away, against 1F at 2 with a side). At the 368 checkpoints of every run in ``runs/`` only 8 lines
change, all of this game, and the 235 lines of the earlier target fixtures' replays do not change.

On the same walk B2F's stairs (5,10) and the ground before them lie past two fossils that close the
only corridor; off their screen the planner did not know them, and the line sent the walk there 4
times, each walk ending "what stands at (13,7) is in the way". ``WayReader`` now closes the template
tile of every object off the screen that never leaves it (``pathfind.Body.still``), as walks already
avoid them: the line then gives what is left elsewhere. Over turns 1751 to 2400 this changes 16 lines,
all on 1F and only their step counts (+2, which the walks themselves walked: "Walked 18 of 46 steps"
under a line that said 44), and at the 368 checkpoints 8 step counts in Viridian City.

A goal's place (WP7.13). ``place_of`` says which place a text such as a goal points at: the places
where a coordinate in it (``coords_in``: "(5,14)", "5,14", "[5,14]", "x=5 y=14") is the tile of a door, stairs, exit mat, sign, person or
thing the memory holds; the current place when it is one of them, else the only one, else none.

Visits (WP7.15). Every real change of the player's map (two readings in a row on different maps;
never a state loaded, never the start of a trial) is an arrival: the place entered gets one more
visit (``Stay.count``), the visit going on there ends and becomes the place's last visit
(``Stay.last``), and the change is added to ``crossings`` (the last ``MAX_CROSSINGS``, with the act).
The place a trial starts in counts as visited once, with no arrival. A visit (``Visit``) keeps the
acts it began and ended in, the conversations and checks started in it, who was met in it and
whether each had been talked to (or checked) before that visit, and its last conversation's speaker
label and quote (``Person.speaker`` / ``quote``: a label only when the game printed one). The rule
is fixed and knows no goal: the last conversation of the visit. Loading a checkpoint adds no visit
and no change: the saved counts and changes are merged like the rest of the memory and the saved
visit going on is taken up (an older memory has none: the visit is begun at the next reading).

``visit_note`` gives, for the act's last map change, the arrival note when the place entered has
``VISITS_SHOWN_FROM`` visits or more ("Professor Oak's Lab, visit 7. You last left it 2 turns ago.
On that visit you talked to 2 people, both talked to before; the last, BLUE, said "What, it's
only RED? Gramps isn't around."", or "...you talked to nobody.") and the departure note when the
place left has that many and the player arrived on a door, stairs or exit mat that leads back ("The
door at (16,13) leads back to Professor Oak's Lab, which you have now visited 6 times. On the visit
you just finished you talked to 1 person you had talked to before."). With both, the departure note
is its first sentence and the quote is cut shorter, then left out, to stay under ``NOTES_CHARS``.
``route_text`` is the route line, while the last ``ROUTE_WINDOW`` acts hold ``ROUTE_MIN`` changes or
more: "Places in order, last 13 turns: (Professor Oak's Lab → Pallet Town) 2 times → your house 1F →
(Pallet Town → Professor Oak's Lab) 3 times" (a cycle of 2 to 4 places that repeats right after
itself is folded; "…" where a loaded state jumped). These say what happened, never that nothing has
changed (people move, and what they say follows the story) and never where to go. Met in a Gemma 4
12B run (Nov 29, 2026): holding "find the professor", the model went between the lab, the town and
the two houses for over 100 turns, recognising each building and expecting another search to pay
off; the ten turns of history never showed the pattern.

Place names are the map names the facts block uses (``Location:``, ``facts.place_label``: the
player's own house is "your house" since WP7.13, and a memory saved before is renamed on loading),
in full (since WP7.49; before, places in the same town as the player lost the town's name, ``your house
1F`` anywhere in Pallet Town, and every town's "Pokémon Center 1F" read alike). An exit used or arrived
through names the part of the place it leads into when that place is spoken of as parts and the part is
known (``parts.dest_name``: "leads to Mt. Moon - B1F (north part)"). With
``ram_facts`` off the facts block is hidden but this block still names places; the exploration
map is itself RAM-derived help, like the coordinates of the text map.

Example (Pallet Town after visiting both houses, the lab and Route 1)::

    Pallet Town, one mark per 5x5 tiles (@ you are here, o walked, . seen, ? not seen yet):
         x0  x5 x10 x15 x20
    y0    .   .   o   .   .
    y5    .   o   @   o   .
    y10   .   .   o   o   .
    y15   ?   .   .   .   .
    Exits seen here:
    - north edge at x=12..13: leads to Route 1
    - door (6,7): leads to your house 1F
    - door (15,7): leads to Rival's House
    - door (16,13): you came in here from Professor Oak's Lab
    People seen here (where last seen), nearest first: fat man (12,18) talked to; woman (5,15) not talked to yet.
    Not seen yet: how far this place goes to the south and east.
    Other places you have been, latest first, with the exits seen there but not used yet: Route 1 (none); ...

Dark places (WP7.62). While a cave is dark (``TileMap.lit``: about one tile around the player in Rock
Tunnel without Flash) only the lit tiles are seen (``_see_dark``), a side is known only once a lit tile shows
its end, and the views the target reckons with are that small (``MapMemory.dark``, ``_view``). The planner's
walks then go only over ground seen (``WayReader.read(seen=...)``, ``pathfind.Terrain.seen``), so the ways,
step counts, "no way found" marks and the target never tell of ground the dark hid; ground not seen counts
for a side where it lies beside a tile the walks reach (``_dark_edge``), a reachable tile names a side only
when its light reaches that side's end (``_end_in_view``, WP7.76; it is often one step away), and which sides a
walk could bring into view is not judged (``_sides_in_view`` gives all four). A memory of a place saved dark before WP7.62 had the whole window marked seen in the dark:
at its first dark reading it is cut back to the light around every tile stood on (``_relight``). Flash lights
the place: from then on its readings are the whole screen again (``dark`` 0).

Ground that changed (WP7.71). Switches (the Pokémon Mansion's), card-key shutters (Silph Co.), boulders and Cut
trees that stand again change a place's parts (``parts.py``) while the memory holds where the player walked. At every
reading on a map the part of the moment around the player is kept (``Explorer.regions``: its tiles and the act, the
latest ``MAX_REGIONS`` per map; saved under ``regions``, a part that is still one of the map's as its first tile), so a
part no way used reaches now that the player stood in, while a walk joined it to the player's part, is told as such
("no way you have used reaches the north-west part now; you have walked there, and until 30 turns ago a walk joined it
to this part: the ground here has changed since", ``parts.part_reach_words``). The part names the texts give are kept
per map (``_note_labels``: the current map's at every reading, every map's when ``PartsBook.version`` changes); a name
given no more, or given to ground mostly elsewhere, is kept in ``retired`` (saved, at most ``MAX_RETIRED``) with its
tiles, and go_to reads it for ``RETIRED_ACTS`` acts (``places.PlaceGuide._renamed``). A boulder seen on arriving at
another tile than the memory last saw it (the game puts boulders back on every load) gives one line in the explored
text for ``MOVED_BACK_ACTS`` acts ("The boulder you last saw at (12,19) is at (7,18) now.", ``moved_back_lines``).
``where_else`` and ``elsewhere_list`` name another place only when its way at those coordinates leads here, or the text
they came from names it (``named``): a walk_to (20,9) on Silph Co. 3F had been answered with a girl in Lavender Town.

A floor switch seen and not pressed, and ground the player walked that is closed again (WP7.79), are left in a place
though no list here holds them: ``lefthere.py`` reads them, the target names them before another place (class 6, "Left
here: ..."), and "Elsewhere, nearest first" waits. After ``TARGET_ACTS`` acts in which nothing about them changed they
are set aside until something does, and the line goes on to another place: "Left here: ... Apart from that, nothing left
here. In Route 23 (...): ...".

Far leftovers (WP7.89). Another place's leftovers are named, by the target's class 4 and by "Elsewhere", only while it is
at most ``NEAR_EXITS`` exits away over the ways used; with only farther places left the target reads "Nothing left to
explore here." (kind ``nothing``: no walk, so an explore finds no target), a held class-4 place that has come to be
farther ends without being set aside, and "Elsewhere" leaves such places out, and places no known way leads to.

Novelty tokens (``novelty_tokens``) are opaque strings for the stuck detector's area notice. They
are about ground, people, text and the story, never about the team's condition:

- ``stood:G.N:bx,by``: coarse blocks stood in (always ``NOVELTY_BLOCK`` tiles); ``map:G.N``.
- ``talked:G.N:id``: a person met for the first time (``Explorer.update``).
- ``text:<digest>`` of the on-screen text once printed, with every number replaced by ``#``, so a
  party menu, a quantity box or a price showing other numbers is not new text.
- From the progress tokens (``NOVELTY_PROGRESS``): ``party:N`` (the team grew), ``milestone:``,
  ``flags:N`` (an item ball taken, a trainer beaten, a story event) and ``vars:`` (story vars).
- ``owned:N``, the number of species owned: one caught, traded for or evolved that was not owned before
  is new, also when it had been met long ago (WP8.59; Terra T16356 caught a Rattata, its 45th species,
  and was told at T16363 that it had "met almost nothing new"). The adapter leaves out the number the game
  started or was resumed with.
- ``item:<id>`` for each kind of item in the bag: an item never held before is new, more of one
  already held is not.
- In a battle only ``foe:<species>`` for each opposing battler: a species not met before.

Left out on purpose (WP4.8): ``exp:`` and ``level:`` (every battle won), money (every battle won,
every purchase), the bag's quantities (a Potion used), a digest of the party's HP, status and PP
(field poison takes 1 HP every few steps), and the battlers' HP and PP. With these in, a model
pacing ten tiles of grass and fighting now and then, or walking poisoned, was "fresh" on most
turns and never heard the notice (T1553 to 1845 and T1892 to 1912 of the Nov 29 run). Blocks
merely glimpsed at the edge of the view (the old ``seen:`` tokens) are not tokens either: they
let a model pacing along one corridor of a town look as if it met something new every few
turns (WP4.7).

A battle is not part of the area rule at all: the adapter gives the core no novelty set while
the mode is battle (``Observation.novelty`` None), and the ``foe:`` tokens and anything met on the
way into the battle come with the first observation after it.
"""
from __future__ import annotations

import copy
import hashlib
import math
import re
import struct
from dataclasses import dataclass, field
from functools import partial
from typing import Any, Callable, Iterable

from harness.gen3 import parts as _parts
from harness.gen3.facts import place_label
from harness.gen3.ground import LeaveRecord, changes
from harness.gen3.lefthere import LeftHere, SwitchSeen
from harness.gen3.localledger import LocalLedger
from harness.gen3.trainers import script_trainer, trainer_name
from harness.gen3.pathfind import Body, Distances, Way, read_terrain, read_unloaded, with_surf
from harness.gen3.tilemap import (
    ANOTHER_LEVEL,
    CRACKED_ICE,
    DIRECTIONS,
    DOOR,
    GRASS,
    OPEN,
    PLAYER,
    PRESS_WARP,
    STEP_WARP,
    THIN_ICE,
    MapNotes,
    PersonNote,
    TileMap,
    arrival_warp,
    object_word,
    strength_on,
)

BLOCK = 5
"""Tiles per side of one block of the rendered grid (for a seen area up to ``MAX_CELLS`` blocks)."""
NOVELTY_BLOCK = 5
"""Tiles per side of one block of the novelty tokens (fixed)."""
MAX_CELLS = 10
"""At most this many blocks across or down; bigger seen areas use bigger blocks."""
MAX_EXITS = 10
"""Exits listed for the current map at most (nearest first past this many)."""
ARRIVAL_REACH = 1
"""Steps from the warp the game put the player on within which the first reading on the new map still
counts as an arrival through it (``Explorer._arrive``): side stairs step the player off by 1, and only
that is credited (a state loaded two tiles below the Viridian Pokémon Center door, with the memory still
in the Center, was credited at 2)."""
MAX_OTHER_MAPS = 5
BEEN_THERE = _parts.BEEN_THERE
"""Of a part of another place the player stood in that the ways used do not lead to as things are now (item 121). Holds
the words ``prompt._UNREACHED`` looks for."""
MAX_OTHER_EXITS = 3
MAX_OTHER_NAMES = 20
"""Places past ``MAX_OTHER_MAPS`` named (name only) on the "Other places" line; the rest are counted."""
MAX_PEOPLE = 6
"""People listed for the current map at most (nearest first)."""
MAX_UNTRIED_EXITS = 3
MAX_UNTRIED_PEOPLE = 2
"""Exits and people (of each kind) named in ``Explorer.untried_text``; the rest is counted."""
MAX_SIGNS = 3
"""Signs read listed for the current map at most (nearest first)."""
SIGN_CHARS = 60
"""A sign's text is kept up to about this many characters (cut at a word)."""
QUOTE_CHARS = 45
"""A person's (or thing's) first text box is kept up to about this many characters (WP7.12): it is
shown for up to six people in the explored text and again in the text map, so shorter than a sign."""
_SPEAKER = re.compile(r"([A-Z][A-Z0-9.'\- ]{0,15}[A-Z0-9.]):\s*(.*)$", re.S)
"""A speaker's label the game prints at the start of a text box: capital letters, then a colon."""
SPEAKER_REACH = 7
"""A stop's message is a person's when its scene turned the player toward them and they stand on that line at
most this many tiles away (WP7.57, ``Explorer._stop_speaker``): half the screen's width."""
LONG_WAY_RATIO = 2
LONG_WAY_EXTRA = 10
"""A way is called long, and its length said, when it is at least ``LONG_WAY_RATIO`` times the
straight distance (across plus down) and at least ``LONG_WAY_EXTRA`` steps more."""
TIMES_SHOWN_FROM = 3
"""An exit's line says "used N times", and a person's or thing's "talked to N times" / "checked N
times", from this many (WP7.12)."""
REPEAT_WINDOW = 20
REPEAT_PASSES = 3
"""Passes through one exit within the last ``REPEAT_WINDOW`` acts from which the way-back note
becomes the count sentence (WP7.12; see "Doors used again and again")."""
WAY_BACK_USES = 2
"""The way-back note is given only while the exit arrived through has been used at most this often
(either way): going in and coming out once each."""
SAME_TEXT_TIMES = 3
SAME_SIGN_TIMES = 2
"""A sign reading that shows the same text as more than this many readings in a row before it gets
the same-text sentence: from the third reading with the same text (WP7.21, ``same_sign_note``)."""
"""A conversation (or check) that shows the same text as at least this many conversations in a
row before it gets the same-text sentence (WP7.12)."""
MAX_ELSEWHERE = 2
"""Other places named in ``untried_text`` when the current place has nothing to name (WP7.12)."""
NEAR_EXITS = 3
"""Another place's leftovers (a way out not used, a side not seen, ground not walked, people, signs and things) are
named, in the target line's "Nothing left here. In X ..." (class 4) and in the untried text's "Elsewhere, nearest
first", only while that place is at most this many exits away over the ways used (WP7.89, the user's decision of
Dec 14, 2026: keep each place's leftovers, bring them up when the player is back near that place). Beyond it the
target line reads ``NOTHING_HERE`` and "Elsewhere" leaves the place out; the place keeps what it has, and the parts
of the place the player is in are named however far. Chosen from the logs: of all class-4 lines of every run before
this, the place named was entered within 30 turns after 72% of lines at 1 exit, 35% at 2, 30% at 3, 13% at 4 to 5
and 2% at 6 to 7. In GPT-6 Luna's game Route 21 - North, 7 exits away, was the line on every Victory Road 1F prompt
whose stairs to 2F were reachable (T53904 to 53912; leaving the cave resets its boulders), and in GPT-6.1 Terra's
"Elsewhere" listed Cinnabar Island's Pokémon Center 2F at 18 exits. Another place with no known way from here is not
near either and is left out of "Elsewhere" too (its WP7.78 form stays for the parts of the place the player is in);
``where_else`` and ``elsewhere_list`` answer a walk_to as before."""
NOTHING_HERE = "Nothing left to explore here that a walk reaches"   # item 160: beside "Not seen yet: ... (no way found)"
"""The target line, with a full stop, when this place has nothing left and every other place that has is more than
``NEAR_EXITS`` exits away (WP7.89). It speaks of this place only: never that nothing is left anywhere."""
VISITS_SHOWN_FROM = 3
"""The arrival and departure notes are given for a place visited at least this often (WP7.15)."""
MAX_CROSSINGS = 12
"""Map changes kept for the route line (WP7.15)."""
ROUTE_WINDOW = 30
ROUTE_MIN = 4
"""The route line is shown while the last ``ROUTE_WINDOW`` acts hold at least ``ROUTE_MIN`` map
changes (WP7.15)."""
ROUTE_CHARS = 160
"""The route line is kept under about this many characters (about 45 tokens at 3.5 a token): the
oldest map changes are left out until it fits."""
NOTES_CHARS = 210
"""The arrival note and the departure note's first sentence together are kept under about this many
characters (about 60 tokens) when both are given: the quote is cut shorter, then left out."""

MOVED_BACK_WORDS = frozenset({"boulder"})
"""Things the game puts back where they started on every load of their map (``Explorer.moved_back``, WP7.71)."""
MOVED_BACK_ACTS = 2
"""The line on a boulder back where it started is given for this many acts after the arrival."""
MAX_REGIONS = 4
"""Ground walked kept per map (``Explorer.regions``, WP7.71): at most this many parts the player stood in. An older one a
newer one holds but for a few tiles is dropped (WP7.77, ``_note_region``), so boulder pushes no longer fill the list."""
MAX_RETIRED = 24
"""Part names given no more kept (``Explorer.retired``, WP7.71)."""
RETIRED_ACTS = 300
"""A part name given no more is still read by go_to for this many acts after (``places.PlaceGuide.resolve``)."""

MEMORY_VERSION = 1
"""Unchanged by the people memory (WP7.5): a map saved without ``people`` simply has none."""

# struct MapHeader (include/global.fieldmap.h): const struct MapLayout *mapLayout at 0x00,
# const struct MapEvents *events at 0x04
HEADER_LAYOUT = 0x00
HEADER_EVENTS = 0x04
# struct MapLayout (include/global.fieldmap.h): s32 width at 0x00, s32 height at 0x04
LAYOUT_SIZE = 0x00
# struct MapEvents: u8 objectEventCount at 0x00; const struct ObjectEventTemplate *objectEvents at 0x04
EVENTS_OBJECT_COUNT = 0x00
EVENTS_OBJECTS = 0x04
# struct ObjectEventTemplate (0x18 bytes): u8 localId 0x00, u16 trainerType 0x0C (objUnion.normal),
# const u8 *script 0x10, u16 flagId 0x14
TEMPLATE_SIZE = 0x18
TEMPLATE_LOCAL_ID = 0x00
TEMPLATE_TRAINER_TYPE = 0x0C
TEMPLATE_SCRIPT = 0x10
TEMPLATE_FLAG = 0x14
# struct ObjectEvent (include/global.fieldmap.h), OBJECT_EVENTS_COUNT 16
OBJECT_EVENT_SIZE = 0x24
OBJECT_EVENTS_COUNT = 16
OBJ_ACTIVE = 0x00                # bit 0
OBJ_GRAPHICS_ID = 0x05
OBJ_LOCAL_ID = 0x08
OBJ_MAP_NUM = 0x09
OBJ_MAP_GROUP = 0x0A
OBJ_CURRENT = 0x10               # struct Coords16 currentCoords (map coordinates + MAP_OFFSET 7)
MAP_OFFSET = 7

SIDES = ("up", "down", "left", "right")
SIDE_WORDS = {"up": "north", "down": "south", "left": "west", "right": "east"}
OPPOSITE = {"up": "down", "down": "up", "left": "right", "right": "left"}

_WALKABLE = frozenset({OPEN, GRASS})
_UNKNOWN = object()

# Exit kinds
K_DOOR, K_ENTRANCE, K_MAT, K_STAIRS, K_EDGE = "door", "entrance", "mat", "stairs", "edge"
HOLE = "hole"
"""``Exit.direction`` of an entrance that is a hole (``TileMap.holes``, WP7.74)."""
BROKEN_ICE = THIN_ICE
"""``Exit.direction`` of an entrance that is thin ice the player fell through (WP7.78, item 69): made by the fall
(``Explorer._fell``), so it is always used; one way, and whole again whenever the place is entered (``FLAG_TEMP``)."""
FALLS = (HOLE, BROKEN_ICE)


def exit_word(kind: str, direction: str | None = None) -> str:
    """The word for an exit of ``kind`` (not an edge): "door", "stairs or entrance", "hole", "thin ice", "exit mat",
    "stairs"."""
    if kind == K_ENTRANCE and direction in FALLS:
        return direction
    return {K_DOOR: "door", K_ENTRANCE: "stairs or entrance", K_MAT: "exit mat", K_STAIRS: "stairs"}[kind]


@dataclass
class Exit:
    kind: str
    direction: str | None = None
    """Press direction for a mat or side stairs; the side of the map for an edge."""
    used: bool = False
    leads_to: str | None = None
    came_from: str | None = None
    leads_key: str | None = None
    """The map (``G.N``) the exit led to when used, with ``leads_to`` (its name). None in a
    memory saved before WP7.8 (``places.py`` then goes by the name if only one place has it)."""
    came_key: str | None = None
    """The map (``G.N``) the player came from when arriving on it, with ``came_from``."""
    tried: bool = False
    """The player walked into it (or pressed its way on it) and stayed on this map (WP7.9)."""
    uses: int = 0
    """Passes through it either way (WP7.12): each time the player left through it and each time
    the player arrived on it. 0 in a memory saved before WP7.12."""
    passes: list[int] = field(default_factory=list)
    """The acts (``Explorer.acts``) of its passes within ``REPEAT_WINDOW`` acts of the latest one,
    oldest first (older ones are dropped as each pass is recorded)."""
    arrived_from: str | None = None
    """The place (its name) the player arrived from on an exit that does not lead back there (WP7.78, item 66:
    a warp whose ROM destination is another map: Lost Cave, Dotted Hole, Seafoam Islands B3F). ``came_from``
    stays None then, so nothing reads the exit as a way back; it is "not used yet" until it is used."""
    arrived_key: str | None = None

    def to_json(self) -> list[Any]:
        out = [self.kind, self.direction, self.used, self.leads_to, self.came_from, self.leads_key, self.came_key,
               self.tried, self.uses, list(self.passes)]
        return out + [self.arrived_from, self.arrived_key] if self.arrived_from else out

    @classmethod
    def from_json(cls, data: list[Any]) -> "Exit":
        kind, direction, used, leads_to, came_from, *rest = data     # five items before WP7.8, seven before WP7.9
        leads_key, came_key, tried, uses, passes = (list(rest) + [None, None, False, 0, []][len(rest):])[:5]
        arrived_from, arrived_key = (list(rest[5:]) + [None, None])[:2]         # WP7.78
        return cls(kind, direction, bool(used), leads_to, came_from,
                   str(leads_key) if leads_key else None, str(came_key) if came_key else None, bool(tried),
                   int(uses or 0), [int(a) for a in passes or ()],   # eight items before WP7.12
                   arrived_from or None, str(arrived_key) if arrived_key else None)

    def passed(self, act: int) -> None:
        """The player went through it (either way) in act ``act``."""
        self.uses += 1
        self.passes = [a for a in self.passes + [act] if act - a < REPEAT_WINDOW]

    def recent(self, act: int) -> list[int]:
        """The acts of its passes within the last ``REPEAT_WINDOW`` acts up to ``act``."""
        return [a for a in self.passes if act - a < REPEAT_WINDOW]


@dataclass
class Person:
    """A person, Pokémon or object with a script that has been on screen, by its ``localId``."""
    word: str
    category: str            # "person", "pokemon" or "thing" (tilemap's categories)
    x: int
    y: int
    """Where it was last seen (people wander)."""
    talked: bool = False
    """The player talked to it (or checked it), or it stopped the player and spoke (a trainer)."""
    gone: bool = False
    """Its map object's flag is set: the game has removed it (taken, left). Not shown."""
    beaten: bool = False
    """A trainer whose trainer flag is set (WP7.9): beaten already (see ``read_people``)."""
    talks: int = 0
    """Conversations (checks) started with it (WP7.12; 0 in a memory saved before)."""
    same: int = 0
    """How many conversations in a row, up to the last one, showed the same text (WP7.12)."""
    said: str | None = None
    """A digest of the text the last conversation showed (``same`` compares against it)."""
    quote: str | None = None
    """The start of the first text box of the latest conversation that showed one, cut at a word
    near ``QUOTE_CHARS`` characters, without a speaker's label (WP7.12)."""
    speaker: str | None = None
    """The speaker's label the game printed at the start of that box ("BLUE" for "BLUE: What,
    ..."), or None. Text the game showed, never a name worked out any other way."""
    trainer: bool = False
    """Its script battles (``PeopleReading.trainers``, WP7.44)."""
    name: str | None = None
    """The name the battle text gives it ("LEADER BROCK"), once it was battled or is beaten (WP7.44);
    kept from then on. None for anyone else."""
    last_act: int | None = None
    """The act (``Explorer.acts``) of the latest conversation whose first box was heard (WP7.74); None
    in a memory saved before, until the next one."""
    known_as: str | None = None
    """The latest speaker's label the game printed for it in any conversation (WP7.74): kept when a
    later first box carries none, so that a note naming it can be matched."""
    rematch: bool = field(default=False, compare=False)
    """WP7.74, not saved: on the current map, ``SaveBlock1.trainerRematches[localId]`` is set now (a Vs Seeker made
    this beaten trainer ready to battle again). Set by the adapter at each reading."""

    def to_json(self) -> list[Any]:
        return [self.word, self.category, self.x, self.y, self.talked, self.gone, self.beaten,
                self.talks, self.same, self.said, self.quote, self.speaker, self.trainer, self.name,
                self.last_act, self.known_as]

    @classmethod
    def from_json(cls, data: list[Any]) -> "Person":
        word, category, x, y, talked, gone, *rest = data          # six items before WP7.9, seven before WP7.12
        beaten, talks, same, said, quote, speaker, trainer, name, last_act, known_as = \
            (list(rest) + [False, 0, 0, None, None, None, False, None, None, None][len(rest):])[:10]
        return cls(str(word), str(category), int(x), int(y), bool(talked), bool(gone), bool(beaten),
                   int(talks or 0), int(same or 0), str(said) if said else None,
                   str(quote) if quote else None, str(speaker) if speaker else None, bool(trainer),
                   str(name) if name else None, int(last_act) if isinstance(last_act, int) else None,
                   str(known_as) if known_as else (str(speaker) if speaker else None))

    @property
    def who(self) -> str:
        """``LEADER BROCK (young man)`` for a trainer with a name (WP7.44), else the word for it."""
        return f"{self.name} ({self.word})" if self.name else self.word

    @property
    def the(self) -> str:
        """``LEADER BROCK (young man)`` or ``the young man``: ``who`` after a verb or preposition."""
        return self.who if self.name else f"the {self.word}"

    @property
    def state(self) -> str:
        """``trainer, already beaten``, ``trainer, not beaten yet`` (battled, WP7.44), ``talked to``, ``not
        talked to yet``, ``checked`` or ``not checked yet``. A trainer not battled yet is not called one."""
        if self.beaten:
            return "trainer, already beaten, ready for a rematch" if self.rematch else "trainer, already beaten"
        if self.trainer and self.name:
            return "trainer, not beaten yet"
        if self.category == "thing":
            return "checked" if self.talked else "not checked yet"
        return "talked to" if self.talked else "not talked to yet"

    def heard(self, box: str) -> None:
        """The first text box of a conversation: keep its start, and its speaker's label."""
        text = " ".join(box.split())
        found = _SPEAKER.match(text)
        self.speaker, text = (found.group(1), found.group(2)) if found else (None, text)
        self.quote = _sign_text(text, QUOTE_CHARS) or None
        if self.speaker:
            self.known_as = self.speaker

    @property
    def said_pair(self) -> tuple[str | None, str | None] | None:
        """(speaker, quote), or None when nothing was heard."""
        return (self.speaker, self.quote) if self.quote or self.speaker else None

    @property
    def waiting(self) -> bool:
        """Not talked to (or checked) yet, and not a trainer already beaten."""
        return not self.talked and not self.beaten

    def label(self, again: bool = False) -> str:
        """``again``: the same words were quoted earlier on the line, so they are "the same"."""
        who = f'{self.who} "{self.speaker}" ({self.x},{self.y})' if self.speaker else f"{self.who} ({self.x},{self.y})"
        state = self.state
        if self.talked and not self.beaten and not self.name and self.talks >= TIMES_SHOWN_FROM:
            state += f" {self.talks} times"
        if self.quote:
            state += f', {"showed" if self.category == "thing" else "said"} ' + ("the same" if again else f'"{self.quote}"')
        return f"{who} {state}"


@dataclass
class SignReads:
    """How often one sign was read, and whether its text stayed the same (WP7.21)."""
    reads: int = 0
    same: int = 0
    """How many readings in a row, up to the last one, showed the same text."""
    said: str | None = None
    """A digest of the text the last reading showed (all its boxes)."""

    def to_json(self) -> list[Any]:
        return [self.reads, self.same, self.said]

    @classmethod
    def from_json(cls, data: list[Any]) -> "SignReads":
        reads, same, said = (list(data) + [0, 0, None])[:3]
        return cls(int(reads or 0), int(same or 0), str(said) if said else None)


@dataclass
class LookReads:
    """How often a tile that can be looked at with A (a bookshelf, a PC, a TV: ``TileMap.looks``,
    WP7.14) was looked at, and the start of the first box it showed (WP7.28)."""
    reads: int = 0
    quote: str | None = None
    """The start of the first text box, cut at a word near ``QUOTE_CHARS`` characters."""

    def to_json(self) -> list[Any]:
        return [self.reads, self.quote]

    @classmethod
    def from_json(cls, data: list[Any]) -> "LookReads":
        reads, quote = (list(data) + [0, None])[:2]
        return cls(int(reads or 0), str(quote) if quote else None)


@dataclass
class MapMemory:
    key: str
    name: str
    width: int
    height: int
    seen: set[tuple[int, int]] = field(default_factory=set)
    stood: set[tuple[int, int]] = field(default_factory=set)
    edges: set[str] = field(default_factory=set)
    """Sides past whose edge some window has reached."""
    exits: dict[tuple[int, int], Exit] = field(default_factory=dict)
    visit: int = 0
    """Order of the last arrival (higher is more recent)."""
    people: dict[int, Person] = field(default_factory=dict)
    """By ``localId``."""
    signs: dict[tuple[int, int], str] = field(default_factory=dict)
    """Signs read (WP7.9): the start of the text, by the sign's tile."""
    sign_reads: dict[tuple[int, int], SignReads] = field(default_factory=dict)
    """Readings of each sign, by the tile its text is kept by in ``signs`` (WP7.21; empty in a
    memory saved before)."""
    looks: dict[tuple[int, int], LookReads] = field(default_factory=dict)
    """Tiles that can be looked at with A and were, with how often and what they showed (WP7.28;
    empty in a memory saved before). Counted like conversations: one per text box that came up
    while the player stood still facing the tile, with no person or sign being read."""
    sign_tiles: dict[tuple[int, int], int] = field(default_factory=dict)
    """Tiles of this map's signs that some side reads, seen on screen, with the sign's script
    (``TileMap.sign_ids``; 0 for none) (WP7.12; empty in a memory saved before)."""
    stops: dict[tuple[int, int], int] = field(default_factory=dict)
    """Tiles where a step started a message by itself (no person, no sign: a script on the tile, such
    as Oak's "Hey! Don't go away yet!" in the lab), with the act it last happened in (WP7.13). The
    exploration target does not lead over them for ``STOP_ACTS`` acts after that. A stop whose message
    ended with the game taking the player to another place is forgotten (WP7.18, ``_forget_carried``).
    Since WP7.19 a stop met ``FIRM_STOP_TIMES`` times with the same message does not lapse (see
    "Stops that hold" in the module docstring; what else is known of each is in ``stop_info``)."""
    stop_info: dict[tuple[int, int], "StopInfo"] = field(default_factory=dict)
    """By the tile of a stop in ``stops``: its message, how often it stopped the player, and what lies
    past it (WP7.19). A stop without an entry (a memory saved before) counts as met once, message
    unknown."""
    stop_watch: dict[tuple[int, int], dict[int, int] | None] = field(default_factory=dict)
    """By the tile of a stop in ``stops``: the values of the flags and vars that decide it, as last taken
    (WP7.54, ``stopwatch.stop_watch``; flag ids below 0x4000, var ids from 0x4000), or None when nothing
    readable decides it: such a stop is forgotten when the story changes, as every stop was before. A stop
    with no entry (just met without a reader, or from a memory saved before) gets one at the next reading
    that can read them ("Stops that hold, second version" in the module docstring)."""
    reach: set[tuple[int, int]] = field(default_factory=set)
    """Tiles the planner found a walk to while the player was on this map (WP7.13; the union over
    the readings that asked for the exploration target; empty in a memory saved before): which
    ground not walked can be reached, for the target line of another place. Since WP7.42 the union
    over the readings of the latest visit only (``reach_visit``): a union over all readings kept a
    tile reached once reached for good, and in the Qwen3.8 Flash game of Dec 3, 2026 Route 2 was told
    "Nothing left here. In Pewter City (...): the door at (25,4) has not been used." on turns 468 to
    474 and 623 to 624 while Pewter City's own explored text said "no way found from here" (a Cut
    tree at (30,5) closes it; an earlier game's reading had not counted the tree)."""
    reach_visit: int = 0
    """The visit (``visit``) whose readings ``reach`` holds; 0 for a memory saved before WP7.42, whose
    ``reach`` is replaced on the next visit."""
    reach_earlier: set[tuple[int, int]] = field(default_factory=set)
    """Of a place of several parts (WP7.43), the tiles ``reach`` held in the parts the latest visit's
    readings have not touched, from the latest visit that did (WP7.50): Route 2's south part keeps what
    was reached there while the player was last in its north part. Only the texts of other places use it
    (``Explorer._reach_of``); the target keeps to ``reach``. Empty for a place of one part, and in a memory
    saved before."""
    rim: set[tuple[int, int]] = field(default_factory=set)
    """Tiles one step past the map's edge (x = -1 or width, y = -1 or height) that have been on
    screen (WP7.17): a map edge that leads on is known only once the tile past it was seen, so the
    exploration target counts the rim as ground to see. A memory saved before has it rebuilt as the
    tiles past each seen edge tile on the sides in ``edges`` (``from_json``)."""
    closed: set[str] = field(default_factory=set)
    """Sides where no other map connects (``TileMap.closed``, WP7.24): past them nothing leads on, so
    the side is known (``edges``) once the map's last row or column there has been on screen, and the
    tiles past it are no ground to see. Empty in a memory saved before, until the next reading there."""

    dark: int | None = None
    """While the place was dark at its last reading (WP7.62, ``TileMap.lit``): how many tiles the light reached
    straight out (1 at the darkest), and the views of the exploration target (``_view``) are that small; 0
    once a reading of it was lit after a dark one (Flash used); None for a place never read dark since
    WP7.62. A memory with None read dark is cut back first (``_relight``)."""

    walk_answers: dict[str, tuple[str, int]] = field(default_factory=dict)
    """By a walk_to or go_to as the model sends it (``{"walk_to": [25, 21]}``): the answer it got the last
    time it was sent here and pressed nothing, and how many times in a row it got that answer (WP7.39,
    ``Explorer.walk_answer``; empty in a memory saved before)."""

    cleared: dict[int, int] = field(default_factory=dict)
    """By ``localId``: a small tree or cracked rock (``CLEARED_VERBS``) seen standing and then gone (cut,
    smashed), with the act it was last seen gone in (WP7.66). Its object flag is a temporary one the game clears
    whenever the map is loaded again, so it stands again after the player leaves and comes back: the texts then
    say "you cut it N turns ago, and it stands again" (``cleared_words``). Empty in a memory saved before."""

    switches: dict[tuple[int, int], SwitchSeen] = field(default_factory=dict)
    sealed: Callable[[tuple[int, int]], bool] | None = field(default=None, repr=False, compare=False)
    """Whether a tile lies on ground nothing leads to (``Explorer._sealed``, WP7.82); set by the explorer, not saved."""
    """Each floor switch the player saw go down: the last act it did, and the ground that opened in that act (WP7.79,
    ``lefthere.SwitchSeen``). Empty in a memory saved before."""

    @property
    def indoors(self) -> bool:
        """No other map connects on any side (a room, a house): known only from a reading since WP7.24."""
        return self.closed >= set(SIDES)

    def inside(self, x: int, y: int) -> bool:
        return 0 <= x < self.width and 0 <= y < self.height

    def sign_group(self, t: tuple[int, int]) -> list[tuple[int, int]]:
        """The tiles seen of the sign on tile ``t`` (``t`` itself included), as ``unread_signs`` groups
        them: those with the same script, or, for a sign with none, the tiles with none side by side."""
        script = self.sign_tiles.get(t)
        if script:
            return sorted({t} | {c for c, k in self.sign_tiles.items() if k == script}, key=lambda p: (p[1], p[0]))
        group, todo = [], [t]
        while todo:
            c = todo.pop()
            if c in group or (c != t and self.sign_tiles.get(c, -1) != 0):
                continue
            group.append(c)
            todo += [(c[0] + dx, c[1] + dy) for dx, dy in DIRECTIONS.values()]
        return sorted(group, key=lambda p: (p[1], p[0]))

    def unread_signs(self) -> list[tuple[int, int]]:
        """Signs seen and not read, one tile each (its first in reading order), in reading order.
        The tiles of one sign are those with the same script; tiles with none (a Pokémon Center or
        Mart sign) side by side are one sign. A sign is read when any of its tiles was read."""
        out: list[tuple[int, int]] = []
        done: set[tuple[int, int]] = set()
        for t in sorted(self.sign_tiles, key=lambda p: (p[1], p[0])):
            if t in done:
                continue
            script = self.sign_tiles[t]
            if script:
                group = [c for c, s in self.sign_tiles.items() if s == script]
            else:
                group, todo = [], [t]
                while todo:
                    c = todo.pop()
                    if c in group or self.sign_tiles.get(c, -1) != 0:
                        continue
                    group.append(c)
                    todo += [(c[0] + dx, c[1] + dy) for dx, dy in DIRECTIONS.values()]
            done.update(group)
            if not any(c in self.signs for c in group):
                out.append(min(group, key=lambda p: (p[1], p[0])))
        return out

    def to_json(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "size": [self.width, self.height],
            "seen": _pack(self.seen, self.width, self.height),
            "stood": _pack(self.stood, self.width, self.height),
            "edges": sorted(self.edges),
            "exits": [[x, y, *e.to_json()] for (x, y), e in sorted(self.exits.items())],
            "visit": self.visit,
            "people": [[lid, *p.to_json()] for lid, p in sorted(self.people.items())],
            **({"signs": [[x, y, t] for (x, y), t in sorted(self.signs.items())]} if self.signs else {}),
            **({"sign_reads": [[x, y, *r.to_json()] for (x, y), r in sorted(self.sign_reads.items())]}
               if self.sign_reads else {}),
            **({"looks": [[x, y, *r.to_json()] for (x, y), r in sorted(self.looks.items())]} if self.looks else {}),
            **({"sign_tiles": [[x, y, k] for (x, y), k in sorted(self.sign_tiles.items())]} if self.sign_tiles else {}),
            **({"reach": _pack(self.reach, self.width, self.height)} if self.reach else {}),
            **({"reach_visit": self.reach_visit} if self.reach and self.reach_visit else {}),
            **({"reach_earlier": _pack(self.reach_earlier, self.width, self.height)} if self.reach_earlier else {}),
            **({"stops": [[x, y, a] for (x, y), a in sorted(self.stops.items())]} if self.stops else {}),
            **({"stop_info": [[x, y, i.times, i.text, _pack(i.behind, self.width, self.height)]
                              for (x, y), i in sorted(self.stop_info.items()) if (x, y) in self.stops]}
               if any(t in self.stops for t in self.stop_info) else {}),
            **({"stop_watch": [[x, y, None if v is None else [[i, n] for i, n in sorted(v.items())]]
                               for (x, y), v in sorted(self.stop_watch.items()) if (x, y) in self.stops]}
               if any(t in self.stops for t in self.stop_watch) else {}),
            **({"rim": _pack({(x + 1, y + 1) for x, y in self.rim}, self.width + 2, self.height + 2)}
               if self.rim else {}),
            **({"closed": sorted(self.closed)} if self.closed else {}),
            **({"walk_answers": [[k, a, n] for k, (a, n) in sorted(self.walk_answers.items())]}
               if self.walk_answers else {}),
            **({"dark": self.dark} if self.dark is not None else {}),
            **({"cleared": [[lid, a] for lid, a in sorted(self.cleared.items())]} if self.cleared else {}),
            **({"switches": [[x, y, s.act, [list(t) for t in s.opened]]
                              for (x, y), s in sorted(self.switches.items())]} if self.switches else {}),
        }

    @classmethod
    def from_json(cls, key: str, data: dict[str, Any]) -> "MapMemory":
        w, h = data["size"]
        m = cls(key, place_label(data["name"]), int(w), int(h))
        m.seen = _unpack(data["seen"], m.width, m.height)
        m.stood = _unpack(data["stood"], m.width, m.height)
        m.edges = set(data["edges"]) & set(SIDES)
        for x, y, *rest in data["exits"]:
            e = m.exits[(int(x), int(y))] = Exit.from_json(rest)
            e.leads_to = place_label(e.leads_to) if e.leads_to else e.leads_to     # labels before WP7.13
            e.came_from = place_label(e.came_from) if e.came_from else e.came_from
        m.visit = int(data["visit"])
        for lid, *rest in data.get("people", ()):     # absent in memories from before WP7.5
            m.people[int(lid)] = Person.from_json(rest)
        for x, y, text in data.get("signs", ()):      # absent before WP7.9, and when none was read
            m.signs[(int(x), int(y))] = _undoubled(str(text))
        for x, y, *rest in data.get("sign_reads", ()):   # absent before WP7.21, and when none was read
            m.sign_reads[(int(x), int(y))] = SignReads.from_json(rest)
        for x, y, *rest in data.get("looks", ()):       # absent before WP7.28, and when none was looked at
            m.looks[(int(x), int(y))] = LookReads.from_json(rest)
        for x, y, k in data.get("sign_tiles", ()):    # absent before WP7.12, and when none was seen
            m.sign_tiles[(int(x), int(y))] = int(k)
        if data.get("reach"):                          # absent before WP7.13
            m.reach = _unpack(data["reach"], m.width, m.height)
            m.reach_visit = int(data.get("reach_visit", 0))   # absent before WP7.42
        if data.get("reach_earlier"):                  # absent before WP7.50
            m.reach_earlier = _unpack(data["reach_earlier"], m.width, m.height)
        for x, y, act in data.get("stops", ()):         # absent before WP7.13, and when there is none
            m.stops[(int(x), int(y))] = int(act)
        for x, y, times, text, behind in data.get("stop_info", ()):    # absent before WP7.19
            if (int(x), int(y)) in m.stops:
                m.stop_info[(int(x), int(y))] = StopInfo(str(text) if text else None, int(times),
                                                         _unpack(behind, m.width, m.height))
        for x, y, values in data.get("stop_watch", ()):     # absent before WP7.54: taken at the next reading
            if (int(x), int(y)) in m.stops:
                m.stop_watch[(int(x), int(y))] = None if values is None else {int(i): int(n) for i, n in values}
        if "rim" in data:
            m.rim = {(x - 1, y - 1) for x, y in _unpack(data["rim"], m.width + 2, m.height + 2)}
        else:                                            # before WP7.17, or none seen: what the edges say
            m.rim = _rim_from_edges(m)
        m.closed = set(data.get("closed", ())) & set(SIDES)   # absent before WP7.24
        for k, a, n in data.get("walk_answers", ()):           # absent before WP7.39
            m.walk_answers[str(k)] = (str(a), int(n))
        if data.get("dark") is not None:                       # absent before WP7.62, and for places never dark
            m.dark = int(data["dark"])
        for lid, act in data.get("cleared", ()):               # absent before WP7.66, and when none was cleared
            m.cleared[int(lid)] = int(act)
        for x, y, act, opened in data.get("switches", ()):     # absent before WP7.79, and when none went down
            m.switches[(int(x), int(y))] = SwitchSeen(int(act), tuple((int(a), int(b)) for a, b in opened))
        return m


@dataclass
class StopInfo:
    """What is known of a stop (``MapMemory.stop_info``, WP7.19)."""
    text: str | None = None
    """The start of the message it showed (about ``SIGN_CHARS`` characters, cut at a word), or None."""
    times: int = 1
    """How many times in a row a step onto the tile started that same message."""
    behind: set[tuple[int, int]] = field(default_factory=set)
    """The tiles of the map the planner reached from where the player stood only over this stop, added
    at each reading on the map that asked (``Explorer._stop_ways``) and kept until the player stands on
    one of them: the planner sees only the people near the screen, so from further away it may find a
    way round that they close. For the lists and the target, here and from another place."""


@dataclass
class Visit:
    """One stay in a place, from the act the player arrived in (or the first reading of a trial) to
    the act the player left in (WP7.15). Built while the player is there; kept as the place's last
    visit once the player leaves."""
    key: str
    began: int
    """``Explorer.acts`` when the visit began."""
    ended: int | None = None
    """``Explorer.acts`` when the player left; None while the visit goes on."""
    talks: int = 0
    """Conversations started with people (and Pokémon) in it."""
    checks: int = 0
    """Checks started with things in it."""
    met: dict[int, tuple[str, bool]] = field(default_factory=dict)
    """Local id -> (category, talked to or checked before this visit) of each one met in it."""
    last: list[Any] | None = None
    """The last conversation (or check) of the visit: [local id, category, word, speaker, quote], and the
    trainer's name (``Person.name``, WP7.44) as a sixth item once known. The speaker and quote are
    ``Person.speaker`` / ``quote`` of its first box (None while it showed none)."""

    def to_json(self) -> list[Any]:
        return [self.key, self.began, self.ended, self.talks, self.checks,
                [[lid, c, b] for lid, (c, b) in sorted(self.met.items())], self.last]

    @classmethod
    def from_json(cls, data: list[Any]) -> "Visit":
        key, began, ended, talks, checks, met, last = data
        return cls(str(key), int(began), None if ended is None else int(ended), int(talks), int(checks),
                   {int(lid): (str(c), bool(b)) for lid, c, b in met}, list(last) if last else None)


@dataclass
class Stay:
    """What the memory keeps of the visits to one place (WP7.15)."""
    name: str
    count: int = 0
    """Visits: one per arrival, and the place a trial starts in counts as visited once."""
    last: Visit | None = None
    """The last visit that ended."""


@dataclass
class VisitNote:
    """The notes of an act's last map change (``Explorer.visit_note``)."""
    text: str
    door: tuple[int, int] | None
    """The tile of the way back the departure note names, when it is given; else None."""
    arrival: bool
    departure: bool


@dataclass
class _Change:
    """The last map change: in which act, from which map to which, and the way back found on
    arrival (tile, kind), if any."""
    act: int
    source: str
    dest: str
    door: tuple[tuple[int, int], str] | None = None


@dataclass(frozen=True)
class PeopleReading:
    """What RAM says about the people of the current map at one reading (``read_people``)."""
    key: str
    """The map (``G.N``) the reading is about."""
    scripted: frozenset[int]
    """Local ids of the map's objects that have a script (others cannot be talked to)."""
    removed: frozenset[int]
    """Local ids whose object flag is set: the game has removed them."""
    talking: int | None
    """Local id of the object an interaction script is running for right now, else None."""
    talking_at: tuple[int, int, str, str] | None = None
    """(x, y, word, category) of that object."""
    beaten: frozenset[int] = frozenset()
    """Local ids of the map's trainers whose trainer flag is set (WP7.9)."""
    arrival: tuple[int, int] | None = None
    """The tile of the warp the player came into the map through (``tilemap.arrival_warp``; WP7.39), None
    when the last map change was no warp (a map's edge, a white-out, Fly). Read here, beside the people,
    since this is the explorer's own reading of the map's events."""
    trainers: frozenset[int] = frozenset()
    """Local ids of the map's objects whose script battles (``trainers.script_trainer``; WP7.44)."""
    names: tuple[tuple[int, str], ...] = ()
    """(local id, the name the battle text gives it) of each trainer beaten, or being battled at this
    reading (WP7.44)."""


def _pack(tiles: set[tuple[int, int]], w: int, h: int) -> str:
    bits = bytearray((w * h + 7) // 8)
    for x, y in tiles:
        i = y * w + x
        bits[i >> 3] |= 1 << (i & 7)
    return bits.hex()


def _unpack(text: str, w: int, h: int) -> set[tuple[int, int]]:
    bits = bytes.fromhex(text)
    out = set()
    for i in range(min(w * h, len(bits) * 8)):
        if bits[i >> 3] >> (i & 7) & 1:
            out.add((i % w, i // w))
    return out


def map_size(bridge, profile) -> tuple[int, int]:
    """Width and height of the loaded map, from ``gMapHeader.mapLayout``."""
    layout = bridge.read32(profile.symbol("gMapHeader") + HEADER_LAYOUT)
    w, h = struct.unpack("<ii", bridge.read_range(layout + LAYOUT_SIZE, 8))
    return w, h


_TEMPLATE_CACHE: dict[int, tuple[tuple[int, bool, int, int | None], ...]] = {}


def _templates(bridge, events: int) -> tuple[tuple[int, bool, int, int | None], ...]:
    """(localId, has a script, flagId, trainer id or None) of each object template of a map
    (ROM data, cached by the address of the map's events). The trainer id is the one the object's
    script battles on its main path within its first commands (``trainers.script_trainer``, WP7.44;
    until then only a script that starts with ``trainerbattle``, as ``CheckTrainer`` in
    src/trainer_see.c reads it for a trainer who looks for the player)."""
    cached = _TEMPLATE_CACHE.get(events)
    if cached is None:
        count = bridge.read8(events + EVENTS_OBJECT_COUNT)
        data = bridge.read_range(bridge.read32(events + EVENTS_OBJECTS), count * TEMPLATE_SIZE) if count else b""
        rows = []
        for i in range(count):
            script = struct.unpack_from("<I", data, i * TEMPLATE_SIZE + TEMPLATE_SCRIPT)[0]
            trainer = script_trainer(bridge, script) if script else None
            rows.append((data[i * TEMPLATE_SIZE + TEMPLATE_LOCAL_ID], script != 0,
                         struct.unpack_from("<H", data, i * TEMPLATE_SIZE + TEMPLATE_FLAG)[0], trainer))
        cached = _TEMPLATE_CACHE[events] = tuple(rows)
    return cached


def trainer_flags_start(profile) -> int:
    """``TRAINER_FLAGS_START`` (include/constants/flags.h: ``FLAG_0x4FF + 1``): the flag of
    trainer id 0; trainer id n's flag is this + n (``GetTrainerFlagFromScriptPointer``)."""
    return profile.flag_id("FLAG_0x4FF") + 1


def read_people(bridge, profile, reader, key: str, trainer_battle: bool = False) -> PeopleReading:
    """The people part of one reading of map ``key`` (``G.N``, the player's map). ``reader``
    is a ``harness.gen3.reader.Reader`` (for flags). ``trainer_battle``: this reading is in a battle
    with a trainer, so the map's trainer whose id is ``gTrainerBattleOpponent_A`` is being battled and
    is named (WP7.44). Reads RAM only.

    The interaction signal (pret src/field_control_avatar.c, src/battle_setup.c): every frame
    the player has control, ``ProcessPlayerFieldInput`` sets ``gSelectedObjectEvent`` to 0
    (``ResetFacingNpcOrSignpostVars``). A press of A at an object
    (``GetInteractedObjectEventScript``, also across a counter) and a trainer who has seen the
    player (``ConfigureAndSetUpOneTrainerBattle``) set it to that object's index and
    ``gSpecialVar_LastTalked`` to its ``localId``, then a script runs with the field locked.
    So while that object's index is selected and its local id is the last talked, a script
    for it is running. Signs and other background events never set them."""
    sym = profile.symbol
    events = bridge.read32(sym("gMapHeader") + HEADER_EVENTS)
    scripted, removed, beaten, trainers, names = set(), set(), set(), set(), []
    first_trainer_flag = opponent = rival = None
    for lid, has_script, flag, trainer in _templates(bridge, events):
        if has_script:
            scripted.add(lid)
        if flag and reader.flag(flag):
            removed.add(lid)
        if trainer is not None:
            trainers.add(lid)
            if first_trainer_flag is None:
                first_trainer_flag = trainer_flags_start(profile)
                opponent = bridge.read16(sym("gTrainerBattleOpponent_A")) if trainer_battle else None
            if reader.flag(first_trainer_flag + trainer):
                beaten.add(lid)
            elif trainer != opponent:
                continue
            if rival is None:
                rival = reader.rival_name()
            name = trainer_name(bridge, profile, trainer, rival)
            if name:
                names.append((lid, name))
    selected = bridge.read8(sym("gSelectedObjectEvent"))
    talking = talking_at = None
    if 0 < selected < OBJECT_EVENTS_COUNT:
        last = bridge.read16(sym("gSpecialVar_LastTalked"))
        obj = bridge.read_range(sym("gObjectEvents") + selected * OBJECT_EVENT_SIZE, OBJECT_EVENT_SIZE)
        group, num = (int(v) for v in key.split("."))
        if obj[OBJ_ACTIVE] & 1 and obj[OBJ_LOCAL_ID] == last and (obj[OBJ_MAP_GROUP], obj[OBJ_MAP_NUM]) == (group, num):
            talking = last
            x, y = (v - MAP_OFFSET for v in struct.unpack_from("<hh", obj, OBJ_CURRENT))
            talking_at = (x, y, *object_word(bridge, profile, obj[OBJ_GRAPHICS_ID]))
    return PeopleReading(key, frozenset(scripted), frozenset(removed), talking, talking_at, frozenset(beaten),
                         arrival_warp(bridge, profile), frozenset(trainers), tuple(names))


@dataclass(frozen=True)
class SignReading:
    """A sign being read at one reading (``read_sign``): its tile and the text on screen."""
    x: int
    y: int
    text: str
    """The text box on screen now, on one line (a sign's text can take several boxes)."""
    lines: tuple[str, ...] = ()
    """The same box line by line (empty: not known, ``text`` is one line). A box that scrolled up a
    line (0xFA) still shows the line before it as its first, and the lines tell that apart (WP7.46)."""


def read_sign(bridge, profile, facts) -> SignReading | None:
    """The sign whose text is on screen at this reading, or None. ``facts`` is this reading's
    ``read_facts`` result. Reads RAM only.

    The game marks a message as a signpost's (``sMsgIsSignpost``, set by ``MsgSetSignpost`` when
    the player presses A at a sign or walks into one, src/field_control_avatar.c) and clears the
    mark on every frame the player has control (``ResetFacingNpcOrSignpostVars``). A sign is
    always read from the tile in front of it, facing it, so the sign is the tile the player
    faces. Other background events (a locked door's message, a bookshelf) are not signposts."""
    if facts.mode == "battle" or not facts.dialog_text or not facts.dialog_text.strip():
        return None
    if bridge.read8(profile.symbol("sMsgIsSignpost")) != 1:
        return None
    # WP7.75: a person's script may draw its own message as a signpost (``signmsg``: the move tutors'
    # EventScript_CanOnlyBeLearnedOnce, "This move can be learned only once. Is that okay?", Terra T15199), which sets
    # the same mark. While a script for an object runs (``read_people``'s signal: the selected object is the last
    # talked to), the text is that person's, not a sign's.
    selected = bridge.read8(profile.symbol("gSelectedObjectEvent"))
    if 0 < selected < OBJECT_EVENTS_COUNT:
        obj = bridge.read_range(profile.symbol("gObjectEvents") + selected * OBJECT_EVENT_SIZE, OBJECT_EVENT_SIZE)
        if obj[OBJ_ACTIVE] & 1 and obj[OBJ_LOCAL_ID] == bridge.read16(profile.symbol("gSpecialVar_LastTalked")):
            return None
    s = facts.snapshot
    if s.facing not in DIRECTIONS:
        return None
    dx, dy = DIRECTIONS[s.facing]
    lines = tuple(" ".join(line.split()) for line in facts.dialog_text.splitlines() if line.strip())
    return SignReading(s.x + dx, s.y + dy, " ".join(facts.dialog_text.split()), lines)


def _sign_boxes(boxes: list[tuple[str, ...]]) -> str:
    """The text of a sign read over ``boxes`` (each a box's lines, in the order they came), on one
    line, each line once (WP7.46): a box that goes on from the one before by printing on is the same
    box, and a box that scrolled up (0xFA) starts with the last lines of the one before, which are
    left out the second time ("PEWTER CITY POKéMON GYM / LEADER: BROCK", then "LEADER: BROCK / The
    Rock-Solid POKéMON TRAINER!" had been kept as "... GYM LEADER: BROCK LEADER: BROCK The...")."""
    out: list[str] = []
    last: tuple[str, ...] = ()
    for box in boxes:
        if last and len(box) >= len(last) and box[:len(last) - 1] == last[:-1] \
                and box[len(last) - 1].startswith(last[-1]):
            out[len(out) - len(last):] = box               # the same box, printing on
        else:
            keep = next((k for k in range(1, len(last)) if box[:len(last) - k] == last[k:]), None)
            out.extend(box[len(last) - keep:] if keep is not None else box)
        last = box
    return " ".join(out)


def _undoubled(text: str) -> str:
    """A sign's text kept before WP7.46 without the line a scrolled box repeated: the first run of two
    or more words given twice in a row is given once ("... GYM LEADER: BROCK LEADER: BROCK The..."). No
    sign read in any kept memory has such a run otherwise."""
    words = text.split()
    for n in range(2, len(words) // 2 + 1):
        for i in range(len(words) - 2 * n + 1):
            if words[i:i + n] == words[i + n:i + 2 * n]:
                return " ".join(words[:i + n] + words[i + 2 * n:])
    return text


def _sign_text(text: str, limit: int = SIGN_CHARS) -> str:
    """The start of a sign's text, cut at a word near ``limit`` characters."""
    words = text.split()
    out = ""
    for w in words:
        if out and len(out) + 1 + len(w) > limit:
            return out + "..."
        out = f"{out} {w}" if out else w
    return out[:limit + 20]


class Explorer:
    """The exploration memory of one trial. See the module docstring."""

    def __init__(self) -> None:
        self.maps: dict[str, MapMemory] = {}
        self.visits = 0
        self._last: tuple[str, int, int] | None = None
        self._ice: dict[tuple[int, int], str] = {}      # the last reading's ``TileMap.ice`` (WP7.78)
        """Map key and position at the last reading, for telling which exit was used."""
        self.here_reach: tuple[str, int, int, frozenset] | None = None
        """(map key, x, y, tiles) of the planner's walks at the last target reading (WP7.76): the ground the player
        can walk to now, for ``PlaceGuide.links_of`` (an exit in the pocket the player stands in is not shut)."""
        self.left: tuple[str, int, int, LeftHere | None] | None = None
        """(map key, x, y, what is still left there besides what this memory lists) of the last reading the adapter took
        it at (WP7.79, ``lefthere.read_left``)."""
        self.ledger = LocalLedger()
        """What changed in the current place on this visit (WP7.81): read by ``Gen3Adapter`` only, beside these texts."""
        self._switches_last: tuple[str, dict[tuple[int, int], bool], Any] | None = None
        """(map key, the floor switches seen there since the player came, the map's blocks) at the last reading (``note_switches``)."""
        self._pressing: tuple[str, tuple[tuple[int, int], ...], int, Any] | None = None
        """(map key, the switches that went down in act, that act, the blocks before it) (``note_switches``)."""
        self._arrival: tuple[str, int, int, str, str | None, str | None] | None = None
        """(map, x, y, came from, travel direction, came from's key) waiting for the map's first
        tile read."""
        self._talking: Any = _UNKNOWN
        """``PeopleReading.talking`` at the last reading (unknown after a jump)."""
        self._sign: tuple[str, int, int] | None = None
        """The sign being read at the last reading (map, x, y), if its text is being recorded."""
        self._reading: tuple[str, int, int, tuple[int, int]] | None = None
        """The sign being read at the last reading (map, x, y, the tile its reads count under)."""
        self._sign_pages: list[str] = []
        """The boxes of that reading so far."""
        self._sign_boxes: list[tuple[str, ...]] = []
        """The same boxes line by line, for the text kept (``_sign_boxes``, WP7.46)."""
        self.signs_done: list[tuple[str, tuple[int, int], int, tuple[int, int]]] = []
        """(map, sign tile, ``SignReads.same``) of each sign reading that ended since ``begin_act``
        (WP7.21)."""
        self.acts = 0
        """Acts begun in this trial (``begin_act``; the adapter calls it once per ``act``): the clock
        of ``Exit.passes``. Saved with the memory, so a resumed trial goes on counting."""
        self.talks_done: list[tuple[str, int, int]] = []
        """(map, local id, ``Person.same``) of each conversation that ended since ``begin_act``."""
        self.talks_begun: list[tuple[str, int]] = []
        self.looks_begun: list[tuple[str, tuple[int, int]]] = []      # looks at look-at tiles in this act (WP7.82)
        """(map, local id) of each conversation that began since ``begin_act`` (WP7.44: the feedback
        names who spoke)."""
        self._conv: tuple[str, int, list[str]] | None = None
        """The conversation going on: (map, local id, the texts shown so far)."""
        self._rows_done: set[tuple[str, tuple[int, int]]] = set()
        self.shut_stops: dict[str, dict[tuple[int, int], frozenset[tuple[int, int]]]] = {}
        """Map key -> the stops there that turn everybody back as the story stands now, each with the tiles its scene
        puts the player on (``_read_shut``, WP7.83). Read at every reading, never saved."""
        self.shut_ground: dict[str, list[tuple[frozenset, frozenset, tuple[int, int]]]] = {}
        """Map key -> for each row of ``shut_stops``: (its tiles, the ground past it, a tile the player is put on)."""
        self._shut_memo: dict[tuple, list] = {}
        self._reach_clean: set[str] = set()
        self._blank_memo: dict[str, tuple] = {}
        """(map key, tile) of the stops whose rows ``_whole_rows`` has completed in this session."""
        self._conv_stop = False
        """The conversation going on is a stop's scene spoken by that person (WP7.57): it lasts while a field
        text box is up, since the game's talking signal stays clear in a coord event's script."""
        self._dialog_before = False
        """A field text box was up at the last reading (for ``MapMemory.stops``)."""
        self._look: tuple[str, tuple[int, int], str | None] | None = None
        """The look at a tile going on (WP7.28): (map, tile, its first box so far, or None once the
        next box came)."""
        self.stays: dict[str, Stay] = {}
        """By map key: the visits to each place (WP7.15)."""
        self.crossings: list[tuple[str, str, int]] = []
        """The last ``MAX_CROSSINGS`` map changes: (from key, to key, act), oldest first."""
        self._visit: Visit | None = None
        """The visit going on (None before the first reading of a trial)."""
        self._change: _Change | None = None
        """The last map change, for ``visit_note``."""
        self.held: dict[str, _Held] = {}
        """By map key: the exploration target given there, kept while it holds (WP7.17)."""
        self.targets_done: list[tuple[str, int, Any, int]] = []
        """(map key, class, identity, act) of targets ended without being reached (no way any more,
        or ``TARGET_ACTS`` acts gone by): not offered again for ``DONE_ACTS`` acts (WP7.17)."""
        self._story: Any = None
        """The adapter's story value at the last reading that had one (``update``)."""
        self._watch: Callable[[str, tuple[int, int]], tuple[dict[int, int], bool] | None] | None = None
        """The ``watch`` of the reading going on (``update``, WP7.54)."""
        self._stop_cache: tuple | None = None
        """(walks, active stops, ``_StopWays``) of the last ``_stop_ways`` call."""
        self._graph: tuple[Any, dict] | None = None
        """(terrain, step graph) for the walks with the stops closed (``pathfind.distances``)."""
        self.parts: Any = None
        """The maps' parts (``parts.PartsBook``, WP7.43; the adapter sets the ROM's), or None: every map one
        place, as before. Kept by ``reset``: it is the ROM's, not the trial's."""
        self.regions: dict[str, list[list[Any]]] = {}
        """By map key: the ground the player could walk while on it (the part of the moment the player stood in,
        with the objects standing then; ``parts.PartsBook.raw``) and the act of the last reading in it, oldest first,
        at most ``MAX_REGIONS`` (WP7.71, "Ground that changed"). A saved entry not yet read back holds the tile it is
        read back from (``_regions_of``)."""
        self.leaves = LeaveRecord()
        """What leaving each map undid, boulders put back and ground closed (``ground.LeaveRecord``, WP7.77)."""
        self.retired: dict[str, tuple[str, frozenset[tuple[int, int]], int]] = {}
        """By a part's full name that the texts gave and give no more ("Silph Co. - 2F (middle part)"): its map, its
        tiles then, and the act it was retired in (WP7.71, ``places.PlaceGuide.resolve``)."""
        self._labels: dict[str, dict[str, frozenset[tuple[int, int]]]] = {}
        """By map key: the part names the texts give there now, with their tiles (``_note_labels``)."""
        self._labels_version: Any = None
        self._arrived_at: tuple[str, int] | None = None
        """(map key, act) of the last arrival on a map (``update``)."""
        self.moved_back: list[tuple[str, str, tuple[int, int], tuple[int, int], int]] = []
        """(map key, word, where the memory last saw it, where it stands now, act) of each boulder seen at another
        tile on arriving than when the player last saw it (WP7.71: the game puts boulders back on every load)."""

    # --- updating ------------------------------------------------------------------

    def reset(self) -> None:
        parts = self.parts
        self.__init__()
        self.parts = parts

    def begin_act(self) -> None:
        """An act (the model's presses of one turn) begins: advance the clock of exit passes and
        forget the conversations ended before it."""
        self.acts += 1
        self.talks_done = []
        self.talks_begun = []
        self.looks_begun = []
        self.signs_done = []

    def forget_position(self) -> None:
        """The game jumped (a state was loaded): the next map change is not an exit used, and
        a conversation running in the loaded state is not one the player started."""
        self._last = None
        self.left = self._switches_last = self._pressing = None
        self._arrival = None
        self._talking = _UNKNOWN
        self._sign = None
        self._reading, self._sign_pages, self._sign_boxes = None, [], []
        self._conv = None
        self._conv_stop = False
        self._look = None
        self._change = None
        self._visit = None        # a loaded memory brings its own (``merge_json``)
        self._story = None        # the loaded state's story is the loaded memory's
        self._stop_cache = None

    def update(self, key: str, name: str, x: int, y: int, tm: TileMap | None,
               size: tuple[int, int] | None, button: str | None,
               people: PeopleReading | None = None, sign: SignReading | None = None,
               facing: str | None = None, dialog: bool = False, text: str | None = None,
               story: Any = None, row: Callable[[tuple[int, int]], Iterable[tuple[int, int]]] | None = None,
               watch: Callable[[str, tuple[int, int]], tuple[dict[int, int], bool] | None] | None = None,
               speaker: Callable[[tuple[int, int]], Any] | None = None, free: bool | None = None,
               scene: Callable[[], Any] | None = None) -> set[str]:
        """One settled reading: the map ``key`` (``G.N``) and its ``name``, the player's tile,
        the tile map if the field is on screen (with the map's ``size``), the direction
        pressed since the previous reading (``up``... or None), what RAM says about the
        map's people (``read_people``), the sign being read (``read_sign``) and the way the
        player faces (else the tile map's, if any), whether a field text box (a message, a
        question) is up and its text (for comparing what a person says from one conversation to
        the next), and ``story``: any value that changes when the story moves on (the adapter's
        set of flags, story vars and milestones; None when it cannot tell, as on a lag frame), which
        clears the stops nothing readable decides (WP7.19, "Stops that hold"; WP7.54), ``row``: given a tile a
        step stopped the player on, the tiles of the coord events that run the same scene (``tilemap.coord_row``),
        stopped with it (WP7.52), and ``watch``: given a map key and a stop's tile, the values of the flags and
        vars that decide that stop and whether a coord event there still fires (``stopwatch``), or None when
        nothing readable decides it (WP7.54; without ``watch`` every stop goes when ``story`` changes, as
        before), and ``speaker``: given a tile a step stopped the player on, who its scene turns to before its
        message (``stopwatch.stop_speaker``: an object's local id, or the way the player is turned), for marking
        that person talked to (WP7.57, ``_stop_speaker``), and ``free``: the player stands free in the field at
        this reading (the mode is overworld and the field is not locked); None when the caller cannot tell, and then
        any reading with no field text box counts as free; and ``scene``: who the map's own scene that shows its first
        message now turned to before it (``stopwatch.scene_speaker``), asked only when a field message opened at this
        reading that no stop, sign or conversation started (the app's first game, item 1: the Viridian Mart's parcel
        scene, after which the clerk stayed "not talked to yet"); that person is counted as talked to, as at a stop.
        A stop is forgotten when the player stands free on its tile: a reading on it in the battle its scene started, or
        while its script still holds the field, is not that (WP7.67: Pokémon Tower 6F's ghost, whose "Be gone... Intruders..." starts a battle on the stop tile,
        was forgotten at the first battle reading). Returns the
        novelty tokens of people met for the first time (``talked:G.N:local id``)."""
        story_moved = False
        if story is not None:
            story_moved = self._story is not None and story != self._story
            self._story = story
        self._watch = watch
        self._check_stops(story_moved)
        last, self._last = self._last, (key, x, y)
        moved = last is not None and last[0] != key
        ice, self._ice = self._ice, dict(getattr(tm, "ice", None) or {}) if tm is not None else {}
        pad = self._pad_used(key, last, x, y)
        if moved:
            source = self.maps.get(last[0])
            direction = button if button in DIRECTIONS else None
            if source is not None:
                if not self._fell(source, last, direction, (x, y), name, key, ice):
                    self._depart(source, last[1], last[2], direction, name, key, (x, y))
                if direction is None and self._dialog_before:
                    _forget_carried(source, self.acts, self.shut_stops.get(source.key, ()))
            self._arrival = (key, x, y, source.name if source is not None else "", direction,
                             source.key if source is not None else None)
            self._arrived_at = (key, self.acts)
            self._cross(last[0], key, name)
        elif self._visit is None or self._visit.key != key:
            self._begin_visit(key, name)          # the start of a trial, or a state loaded without one
        tiles =tm if tm is not None and tm.map_id == _map_id(key) and size is not None else None
        talking_before = self._talking
        if people is not None:
            self._talking = people.talking if people.key == key else None
        m = self.maps.get(key)
        if m is None:
            if tiles is None:
                return set()      # nothing of this map on screen yet
            m = self.maps[key] = MapMemory(key, name, size[0], size[1])
            m.sealed = partial(self._sealed, key)
        if moved or m.visit == 0:
            self.visits += 1
            m.visit = self.visits
        if tiles is not None:
            self._see(m, tiles)
        if pad is not None:
            self._through_pad(m, pad, (x, y), name)
        if row is not None and m.stops:
            self._whole_rows(m, row)
        if m.inside(x, y):
            m.stood.add((x, y))
            m.seen.add((x, y))
            if self.parts is not None and hasattr(self.parts, "raw"):
                self._note_region(m, x, y)
                self._note_labels(key)
        if self._arrival is not None and self._arrival[0] == key and tiles is not None:
            self._arrive(m, people.arrival if people is not None and people.key == key else None)
        if facing is None and tiles is not None:
            facing = tiles.facing
        if facing in DIRECTIONS and last is not None and last[0] == key and (last[1], last[2]) == (x, y) \
                and ((facing == button and free is not False) or dialog):
            # Item 176 (Qwen 4 T22038, coach note): a press that only turned the player toward the stairs started a
            # wild battle there, and the stairs (34,9) read "tried, did not lead anywhere" until the model used them;
            # a press is a try only when the reading after it has the player free (None: a caller that cannot say).
            self._bumped(m, x, y, facing)
        stop_talk = None
        if dialog and not self._dialog_before and last is not None and last[0] == key and (last[1], last[2]) != (x, y) \
                and sign is None and (people is None or people.talking is None) and m.inside(x, y):
            self._stopped(m, (x, y), text)      # a step onto this tile started a message (WP7.13)
            if speaker is not None and tiles is not None:
                stop_talk = self._stop_speaker(tiles, (x, y), speaker((x, y)))
            tiles_row = [(x, y)]
            for t in sorted(row((x, y)) if row is not None else ()):    # and the rest of its row (WP7.52)
                if t != (x, y) and m.inside(*t):
                    self._stopped(m, t, text)
                    tiles_row.append(t)
            # one guard's row was met as often as its most met tile (WP7.57: a step onto the next tile of the
            # row had counted as a first meeting, so the row was never firm there)
            same = [m.stop_info[t] for t in tiles_row if t in m.stop_info and m.stop_info[t].text == m.stop_info[(x, y)].text]
            most = max(i.times for i in same)
            for i in same:
                i.times = most
        elif dialog and not self._dialog_before and scene is not None and tiles is not None and sign is None \
                and (people is None or people.talking is None):
            stop_talk = self._stop_speaker(tiles, (x, y), scene())     # a scene of the map's own spoke (item 1)
        elif (not dialog if free is None else free) and (x, y) in m.stops and last is not None and last[0] == key:
            _drop_stop(m, (x, y))               # free on it after its scene: the tile turns nobody back (WP7.18)
        if not dialog:
            for info in m.stop_info.values():
                if (x, y) in info.behind:       # the player got there: it is not past the stop (WP7.19)
                    info.behind = set()
        if m.stops:
            self._read_shut()                   # a stop met at this reading, or a row made whole (WP7.83)
        still = last is not None and last[0] == key and (last[1], last[2]) == (x, y)
        self._look_at(m, tiles, x, y, facing, still, dialog, text, sign,
                      people.talking if people is not None and people.key == key else None)
        self._dialog_before = dialog
        self._read_sign(m, sign)
        if people is None or people.key != key:
            return set()
        return self._meet(m, tiles, people, talking_before, text, stop_talk, dialog)

    def switches_here(self, key: str) -> frozenset[tuple[int, int]]:
        """The floor switches on the screen since the player came to map ``key`` (``note_switches``)."""
        last = self._switches_last
        return frozenset(last[1]) if last is not None and last[0] == key else frozenset()

    def note_switches(self, key: str, pressed: dict[tuple[int, int], bool], rows) -> None:
        """One settled reading of the floor switches seen on map ``key`` (``tilemap.switch_pressed``) and of the map's
        blocks (``ground.read_ground``): the ones that went down since the last reading, and the ground that opened in
        that act (WP7.79)."""
        m = self.maps.get(key)
        if m is None:
            return
        last, self._switches_last = self._switches_last, (key, dict(pressed), rows)
        down = [t for t, on in pressed.items() if on and last is not None and last[0] == key and last[1].get(t) is False]
        if down:
            for t in down:
                m.switches[t] = SwitchSeen(self.acts)
            self._pressing = (key, tuple(down), self.acts, last[2])
        if self._pressing is not None:
            where, tiles, act, before = self._pressing
            if where != key or act != self.acts:
                self._pressing = None
            elif (opened := changes(before, rows)[0]):
                for t in tiles:
                    m.switches[t].opened = tuple(opened)

    def left_here(self, key: str, x: int, y: int) -> LeftHere | None:
        """What the adapter read as left in map ``key`` with the player at (x, y) (``lefthere.read_left``), if it did."""
        return self.left[3] if self.left is not None and self.left[:3] == (key, x, y) else None

    def _whole_rows(self, m: MapMemory, row: Callable[[tuple[int, int]], Iterable[tuple[int, int]]]) -> None:
        """Each stop of the current map ``m`` stands for its whole row (``tilemap.coord_row``), met as often as
        its most met tile with the same message: once per stop and session, for a memory kept before WP7.57,
        where a guard of the Saffron gates had a row of one tile met twice and a neighbour met once, which
        lapsed (``STOP_ACTS``) and let walks and the exit list go round the guard. Only a stop whose coord event
        fires now (its values were read, ``stop_watch``): Oak's "Don't go away yet!" in a memory kept after the
        rival battle stays one tile."""
        for t in sorted(m.stops):
            if (m.key, t) in self._rows_done or t not in m.stops:
                continue
            if not isinstance(m.stop_watch.get(t), dict) and t not in self.shut_stops.get(m.key, ()):
                continue            # its event does not fire now, or nothing readable decides it: left as it is
            self._rows_done.add((m.key, t))
            info = m.stop_info.get(t)
            group = [t]
            for u in sorted(row(t)):
                if u == t or not m.inside(*u):
                    continue
                self._rows_done.add((m.key, u))
                if u not in m.stops:
                    m.stops[u] = m.stops[t]
                    if info is not None:
                        m.stop_info[u] = StopInfo(info.text, info.times, set(info.behind))
                    if t in m.stop_watch and m.stop_watch[t] is None:
                        m.stop_watch[u] = None
                group.append(u)
            same = [m.stop_info[u] for u in group if u in m.stop_info and info is not None
                    and m.stop_info[u].text == info.text]
            if same:
                most = max(i.times for i in same)
                for i in same:
                    i.times = most
                last = max(m.stops[u] for u in group if u in m.stops)
                for u in group:
                    if u in m.stop_info and any(m.stop_info[u] is i for i in same):
                        m.stops[u] = last

    def _stop_speaker(self, tiles: TileMap, at: tuple[int, int], said: Any) -> int | None:
        """The local id of the person on screen whose words a stop's message is (WP7.57), or None when that
        is not sure: the object its scene moved or turned before the message, when it is on screen; else,
        when the scene turned the player one way, the nearest person on screen on that line within
        ``SPEAKER_REACH`` tiles (the Saffron gates' guards stand 4 tiles to the side of their rows). Never
        a thing (an item ball, a sign)."""
        if said is None:
            return None
        people = [t for t in tiles.things if t.local_id >= 0 and t.category != "thing"]
        if said.local_id is not None:
            return said.local_id if any(t.local_id == said.local_id for t in people) else None
        if said.faces not in DIRECTIONS:
            return None
        dx, dy = DIRECTIONS[said.faces]
        best = None
        for t in people:
            ox, oy = t.x - at[0], t.y - at[1]
            n = ox * dx + oy * dy
            if 0 < n <= SPEAKER_REACH and (ox, oy) == (dx * n, dy * n) and (best is None or n < best[0]):
                best = (n, t.local_id)
        return best[1] if best is not None else None

    def _look_at(self, m: MapMemory, tiles: TileMap | None, x: int, y: int, facing: str | None, still: bool,
                 dialog: bool, text: str | None, sign: SignReading | None, talking: int | None) -> None:
        """Count a look at a tile that can be looked at with A (WP7.28): a field text box came up at
        this reading, the player stood still since the last one, facing a tile the tile map marks
        as such (``TileMap.looks``), and no sign or person is being read. The first box's start is
        kept (the box may still have been printing at the first reading: a longer reading of the
        same box replaces it)."""
        if not dialog:
            self._look = None
            return
        if self._look is not None:
            key, tile, first = self._look
            r = m.looks.get(tile) if key == m.key else None
            if r is not None and first is not None and text:
                flat = " ".join(text.split())
                if flat != first and flat.startswith(first):
                    r.quote = _sign_text(flat, QUOTE_CHARS) or None
                    self._look = (key, tile, flat)
                elif flat != first:
                    self._look = (key, tile, None)       # the next box: the first one is kept
            return
        if self._dialog_before or not still or sign is not None or talking is not None or tiles is None \
                or facing not in DIRECTIONS:
            return
        dx, dy = DIRECTIONS[facing]
        tile = (x + dx, y + dy)
        if tile not in tiles.looks or not m.inside(*tile):
            return
        r = m.looks.setdefault(tile, LookReads())
        r.reads += 1
        flat = " ".join(text.split()) if text else None
        if flat:
            r.quote = _sign_text(flat, QUOTE_CHARS) or None
        self._look = (m.key, tile, flat)
        self.looks_begun.append((m.key, tile))

    def _end_talk(self) -> None:
        """The conversation going on has ended: compare its text with the one before."""
        key, lid, pages = self._conv
        self._conv = None
        self._conv_stop = False
        m = self.maps.get(key)
        p = m.people.get(lid) if m is not None else None
        if p is None or not pages:
            return              # no text was read in it: nothing to compare
        said = _digest("\n".join(pages))
        p.same = p.same + 1 if said == p.said else 1
        p.said = said
        self.talks_done.append((key, lid, p.same))

    def _meet(self, m: MapMemory, tm: TileMap | None, people: PeopleReading, talking_before,
              text: str | None = None, stop_talk: int | None = None, dialog: bool = False) -> set[str]:
        """Remember who is on screen; mark the one a conversation has just started with, count
        the conversations with each and compare what each showed with the one before. ``stop_talk``: the
        person whose words a stop's message, which began at this reading, is (``_stop_speaker``, WP7.57)."""
        lid = people.talking
        held = self._conv_stop and dialog and lid is None and self._conv is not None and self._conv[0] == m.key \
            and stop_talk is None
        if self._conv is not None and not held and (self._conv[0], self._conv[1]) != (m.key, lid):
            self._end_talk()
        if self._conv is not None and text and text not in self._conv[2]:
            self._conv[2].append(text)
            if len(self._conv[2]) == 1:
                self._first_box(m, self._conv[1], text)
        if stop_talk is not None:
            tokens = self._meet_people(m, tm, people, talking_before)
            return tokens | self._stop_said(m, stop_talk, text) if stop_talk in m.people else tokens
        prior = m.people.get(lid) if lid is not None else None
        was = prior is not None and (prior.talked or prior.talks > 0)     # before this conversation
        tokens = self._meet_people(m, tm, people, talking_before)
        if self._conv is None and lid is not None and talking_before is not _UNKNOWN and talking_before != lid \
                and lid in m.people:
            m.people[lid].talks += 1
            self.talks_begun.append((m.key, lid))
            self._conv = (m.key, lid, [text] if text else [])
            self._visit_talk(m.key, lid, m.people[lid], was)
            if text:
                self._first_box(m, lid, text)
        return tokens

    def _stop_said(self, m: MapMemory, lid: int, text: str | None) -> set[str]:
        """A stop's message began, in the words of the person ``lid`` (WP7.57): counted as a conversation
        with them, as if the player had talked to them, with its text and the same-text count."""
        p = m.people[lid]
        was = p.talked or p.talks > 0
        p.talks += 1
        self.talks_begun.append((m.key, lid))
        self._conv, self._conv_stop = (m.key, lid, [text] if text else []), True
        self._visit_talk(m.key, lid, p, was)
        if text:
            self._first_box(m, lid, text)
        if p.talked:
            return set()
        p.talked = True
        return {f"talked:{m.key}:{lid}"}

    def spoke(self, key: str, lid: int, text: str) -> set[str]:
        """A whole conversation with object ``lid`` of map ``key`` that began and ended between two readings, its
        message closing by itself (item 123: Terra pressed A at the Jigglypuff of Pewter City's Pokémon Center on four
        visits, read "JIGGLYPUFF: Puu pupuu!" and was sent back for "1 person not talked to"). Counted as any other."""
        m = self.maps.get(key)
        if m is None or lid not in m.people:
            return set()
        if self._conv is not None:
            self._end_talk()
        tokens = self._stop_said(m, lid, text)
        self._end_talk()
        return tokens

    def _first_box(self, m: MapMemory, lid: int, text: str) -> None:
        p = m.people.get(lid)
        if p is not None:
            p.heard(text)
            p.last_act = self.acts
            v = self._visit
            if v is not None and v.key == m.key and v.last is not None and v.last[0] == lid:
                v.last[3:5] = [p.speaker, p.quote]

    # --- visits (WP7.15) -------------------------------------------------------------

    def _begin_visit(self, key: str, name: str) -> None:
        """A visit with no arrival: the place a trial starts in (counted once if never counted), or
        the place a state was loaded in when the saved memory had no visit going on there."""
        stay = self.stays.setdefault(key, Stay(name))
        stay.name = name
        stay.count = max(stay.count, 1)
        self._visit = Visit(key, self.acts)

    def _cross(self, source: str, dest: str, name: str) -> None:
        """A real change of map (the player was on ``source`` at the reading before): the visit
        there ends, one to ``dest`` (named ``name``) begins and is counted."""
        v = self._visit
        if v is not None and v.key == source:
            v.ended = self.acts
            self.stays.setdefault(source, Stay(self.maps[source].name if source in self.maps else "")).last = v
        self.crossings = (self.crossings + [(source, dest, self.acts)])[-MAX_CROSSINGS:]
        stay = self.stays.setdefault(dest, Stay(name))
        stay.name = name
        stay.count += 1
        self._visit = Visit(dest, self.acts)
        self._change = _Change(self.acts, source, dest)

    def _visit_talk(self, key: str, lid: int, p: Person, was: bool) -> None:
        """A conversation (or check) with ``p`` started; ``was``: talked to or checked before it."""
        v = self._visit
        if v is None or v.key != key:
            return
        if p.category == "thing":
            v.checks += 1
        else:
            v.talks += 1
        v.met.setdefault(lid, (p.category, was))
        v.last = [lid, p.category, p.word, None, None] + ([p.name] if p.name else [])

    def visit_note(self) -> VisitNote | None:
        """The notes for the map change of the act going on (the last one, when it made several),
        or None (module docstring, "Visits"): the arrival note when the place entered has been
        visited ``VISITS_SHOWN_FROM`` times or more, and the departure note when the place left has
        and the way back to it is known (a door, stairs or exit mat, not a map edge)."""
        ch = self._change
        if ch is None or ch.act != self.acts:
            return None
        here = self.stays.get(ch.dest)
        short = _shortener(here.name if here is not None else "")
        arrival = self._arrival_text(ch, short, QUOTE_CHARS)
        departure = self._departure_text(ch, short)
        if arrival is None and departure is None:
            return None
        door = ch.door[0] if departure is not None else None
        if arrival is None:
            return VisitNote(" ".join(departure), door, False, True)
        if departure is None:
            return VisitNote(arrival, None, True, False)
        first = departure[0]
        for chars, compact in ((QUOTE_CHARS, False), (24, False), (0, False), (0, True)):
            text = f"{self._arrival_text(ch, short, chars, compact)} {first}"
            if len(text) <= NOTES_CHARS:
                break
        return VisitNote(text, door, True, True)

    def _arrival_text(self, ch: _Change, short, quote_chars: int, compact: bool = False) -> str | None:
        stay = self.stays.get(ch.dest)
        if stay is None or stay.count < VISITS_SHOWN_FROM:
            return None
        text = f"{short(stay.name)}, visit {stay.count}."
        prev = stay.last
        if prev is not None and prev.ended is not None:
            ago = self.acts - prev.ended
            text += " You left it earlier in this turn." if ago <= 0 else f" You last left it {_count(ago, 'turn', 'turns')} ago."
            text += _sentence(f" On that visit you {_met_words(prev, compact)}{_last_words(prev, quote_chars)}")
        return text

    def _departure_text(self, ch: _Change, short) -> tuple[str, ...] | None:
        stay = self.stays.get(ch.source)
        if stay is None or stay.count < VISITS_SHOWN_FROM or ch.door is None:
            return None
        (x, y), kind = ch.door
        word = {K_DOOR: "door", K_ENTRANCE: "stairs or entrance", K_MAT: "exit mat", K_STAIRS: "stairs"}[kind]
        lead = "lead" if kind in (K_STAIRS, K_ENTRANCE) else "leads"
        first = (f"The {word} at ({x},{y}) {lead} back to {short(stay.name)}, "
                 f"which you have now visited {stay.count} times.")
        v = stay.last
        if v is None or v.ended != ch.act:
            return (first,)
        return first, _sentence(f"On the visit you just finished you {_met_words(v)}")

    def route_text(self, key: str) -> str | None:
        """The places the player went through, in order, while the last ``ROUTE_WINDOW`` acts hold
        at least ``ROUTE_MIN`` map changes (module docstring, "Visits"), or None. A cycle repeated
        right after itself is folded ("(Pallet Town → Professor Oak's Lab) 4 times"); the oldest
        changes are left out until the line is under about ``ROUTE_CHARS`` characters. ``key`` is
        the current map, for the short names."""
        recent = [c for c in self.crossings if self.acts - c[2] < ROUTE_WINDOW]
        if len(recent) < ROUTE_MIN:
            return None
        here = self.stays.get(key) or self.maps.get(key)
        short = _shortener(here.name if here is not None else "")
        text = ""
        for start in range(len(recent) - ROUTE_MIN + 1):
            text = self._route(recent[start:], short)
            if len(text) <= ROUTE_CHARS:
                break
        return text

    def _route(self, crossings: list[tuple[str, str, int]], short) -> str:
        keys = [crossings[0][0]]
        for source, dest, _ in crossings:
            if source != keys[-1]:
                keys.append("")              # the game jumped (a state was loaded)
                keys.append(source)
            keys.append(dest)
        parts = []
        for item, times in _fold(keys):
            words = " → ".join(self._place_name(k, short) for k in item)
            parts.append(f"({words}) {times} times" if times > 1 else words)
        span = self.acts - crossings[0][2] + 1
        return f"Places in order, last {_count(span, 'turn', 'turns')}: " + " → ".join(parts)

    def _place_name(self, key: str, short) -> str:
        if not key:
            return "…"
        stay = self.stays.get(key)
        name = stay.name if stay is not None and stay.name else self.maps[key].name if key in self.maps else key
        return short(name)

    def _meet_people(self, m: MapMemory, tm: TileMap | None, people: PeopleReading, talking_before) -> set[str]:
        """Remember who is on screen; mark the one a conversation has just started with."""
        if tm is not None:
            for t in tm.things:
                if t.local_id < 0 or t.local_id not in people.scripted:
                    continue
                word = t.word.removesuffix(ANOTHER_LEVEL)
                p = m.people.get(t.local_id)
                if p is None:
                    m.people[t.local_id] = Person(word, t.category, t.x, t.y)
                else:
                    if word in MOVED_BACK_WORDS and p.word == word and (p.x, p.y) != (t.x, t.y) \
                            and self._arrived_at == (m.key, self.acts):
                        self._moved_back(m.key, word, (p.x, p.y), (t.x, t.y))
                    p.word, p.category, p.x, p.y = word, t.category, t.x, t.y
        names = dict(people.names)
        for lid, p in m.people.items():
            if lid in people.removed and not p.gone and p.category == "thing" and p.word in CLEARED_VERBS:
                m.cleared[lid] = self.acts          # cut or smashed while the player was here (WP7.66)
            p.gone = lid in people.removed
            p.beaten = lid in people.beaten
            p.trainer = lid in people.trainers
            if lid in names and p.name != names[lid]:
                p.name = names[lid]                 # battled or beaten: named from now on (WP7.44)
                v = self._visit
                if v is not None and v.key == m.key and v.last is not None and v.last[0] == lid:
                    v.last[5:] = [p.name]
        lid = people.talking
        # Only the start of a conversation counts (the reading before showed none, or another
        # one), and never one already running when a state was loaded.
        if lid is None or talking_before is _UNKNOWN or talking_before == lid:
            return set()
        p = m.people.get(lid)
        if p is None:
            if people.talking_at is None:
                return set()
            px, py, word, category = people.talking_at
            p = m.people[lid] = Person(word, category, px, py)
        if p.talked:
            return set()
        p.talked = True
        return {f"talked:{m.key}:{lid}"}

    def _see(self, m: MapMemory, tm: TileMap) -> None:
        if tm.dark:
            self._see_dark(m, tm)
            return
        if m.dark:
            m.dark = 0                  # lit now (WP7.62): the screen shows all of it again
        left, top = tm.left, tm.top
        right, bottom = left + tm.width - 1, top + tm.height - 1
        if left < 0:
            m.edges.add("left")
        if top < 0:
            m.edges.add("up")
        if right >= m.width:
            m.edges.add("right")
        if bottom >= m.height:
            m.edges.add("down")
        x0, x1 = max(left, 0), min(right, m.width - 1)
        y0, y1 = max(top, 0), min(bottom, m.height - 1)
        # Where no map connects, the last row or column on screen is the end of the place (WP7.24): a
        # Pokémon Center 15 tiles wide seen from its middle column showed both ends and nothing past them.
        if tm.closed:
            m.closed = set(tm.closed)
            for side, at_end in (("left", left <= 0), ("up", top <= 0),
                                 ("right", right >= m.width - 1), ("down", bottom >= m.height - 1)):
                if side in m.closed and at_end:
                    m.edges.add(side)
        for yy in range(y0, y1 + 1):
            for xx in range(x0, x1 + 1):
                m.seen.add((xx, yy))
        for yy in (-1, m.height):
            if top <= yy <= bottom:
                m.rim.update((xx, yy) for xx in range(x0, x1 + 1))
        for xx in (-1, m.width):
            if left <= xx <= right:
                m.rim.update((xx, yy) for yy in range(y0, y1 + 1))
        self._see_things(m, tm, x0, y0, x1, y1)

    def _see_dark(self, m: MapMemory, tm: TileMap) -> None:
        """``_see`` while the map is dark (WP7.62): only the lit tiles (``TileMap.lit``) are seen, and a side is
        known (``edges``) only when a lit tile lies past its edge, or on its last row or column where no map
        connects. A memory of this map from before WP7.62 (``dark`` None) had the whole screen marked seen in
        the dark: it is first cut back to what the light showed around every tile stood on (``_relight``)."""
        px, py = tm.player
        offsets = {(x - px, y - py) for x, y in tm.lit}
        if tm.closed:
            m.closed = set(tm.closed)
        if m.dark is None and m.seen:
            _relight(m, offsets)
        m.dark = max(tm.dark_reach, 1)
        for xx, yy in tm.lit:
            if m.inside(xx, yy):
                m.seen.add((xx, yy))
            elif _past_side(m, xx, yy) is not None:
                m.rim.add((xx, yy))
            for side in _sides_shown(m, xx, yy):
                m.edges.add(side)
        xs, ys = [t[0] for t in tm.lit], [t[1] for t in tm.lit]
        self._see_things(m, tm, max(min(xs), 0), max(min(ys), 0), min(max(xs), m.width - 1), min(max(ys), m.height - 1))

    def _see_things(self, m: MapMemory, tm: TileMap, x0: int, y0: int, x1: int, y1: int) -> None:
        """The signs, exits and map edges with a way on that the tiles (x0..x1, y0..y1) of ``tm`` show."""
        left, top = tm.left, tm.top
        for t, (walk, look) in tm.signs.items():
            if (walk or look) and m.inside(*t) and t not in tm.beyond:
                m.sign_tiles[t] = tm.sign_ids.get(t, 0)

        def cls(xx: int, yy: int) -> str | None:
            c = tm.at(xx, yy)
            return tm.under if c == PLAYER else c

        for yy in range(y0, y1 + 1):
            row = tm.rows[yy - top]
            for xx in range(x0, x1 + 1):
                c = row[xx - left]
                if c == PLAYER:
                    c = tm.under
                if c == DOOR:
                    m.exits.setdefault((xx, yy), Exit(K_DOOR))
                elif c == STEP_WARP:
                    hole = (xx, yy) in getattr(tm, "holes", ())
                    e = m.exits.setdefault((xx, yy), Exit(K_ENTRANCE, HOLE if hole else None))
                    if hole and e.kind == K_ENTRANCE and e.direction is None:
                        e.direction = HOLE          # WP7.74: a memory saved before learns it on sight
                elif c == PRESS_WARP and (xx, yy) in tm.press:
                    kind = K_STAIRS if (xx, yy) in tm.stairs else K_MAT
                    m.exits.setdefault((xx, yy), Exit(kind, tm.press[(xx, yy)]))
        # Map edges with a way on: a walkable edge tile and a walkable tile past it.
        for side in SIDES:
            dx, dy = DIRECTIONS[side]
            if side in ("up", "down"):
                yy = 0 if side == "up" else m.height - 1
                if not y0 <= yy <= y1:
                    continue
                tiles = [(xx, yy) for xx in range(x0, x1 + 1)]
            else:
                xx = 0 if side == "left" else m.width - 1
                if not x0 <= xx <= x1:
                    continue
                tiles = [(xx, yy) for yy in range(y0, y1 + 1)]
            for tx, ty in tiles:
                if cls(tx, ty) in _WALKABLE and cls(tx + dx, ty + dy) in _WALKABLE:
                    m.exits.setdefault((tx, ty), Exit(K_EDGE, side))

    def _pad_used(self, key: str, last: tuple[str, int, int] | None, x: int, y: int) -> tuple[int, int] | None:
        """The warp pad of map ``key`` (a warp whose destination is the same map, ``PartsBook.pads``) that took the
        player from beside or on it at the last reading (``last``) to (x, y), or None (WP7.64)."""
        if last is None or last[0] != key or (last[1], last[2]) == (x, y) or self.parts is None:
            return None
        if abs(last[1] - x) + abs(last[2] - y) <= 2:
            return None          # a step, or a ledge jump: no warp moves the player so little
        pads = getattr(self.parts, "pads", None)
        for p, there in sorted((pads(key) if pads is not None else {}).items()):
            if there == (x, y) and abs(p[0] - last[1]) + abs(p[1] - last[2]) <= 1:
                return p
        return None

    def _through_pad(self, m: MapMemory, pad: tuple[int, int], there: tuple[int, int], name: str) -> None:
        """The player went through the warp pad ``pad`` of ``m`` to ``there`` on the same map (WP7.64): the pad is
        used and leads to this place, and the pad arrived on was arrived through, as for an exit to another map.
        Before, neither was marked: the exit lines kept "(29,14) ... not used yet" and the target "A way out of here
        you have not used: the stairs or entrance (32,20)" for about 400 turns of uses (terra T3861, T4075)."""
        e = m.exits.get(pad)
        if e is not None:
            e.used, e.leads_to, e.leads_key = True, name, m.key
            e.passed(self.acts)
        d = m.exits.get(there)
        if d is None and m.inside(*there):
            # the reading may come before the field is drawn again (the warp's fade): the tile is a warp (ROM)
            d = m.exits[there] = Exit(K_ENTRANCE)
        if d is not None:
            d.passed(self.acts)
            self._came(m, there, d, name, m.key)

    def _fell(self, m: MapMemory, last, direction: str | None, landed: tuple[int, int], to: str, to_key: str,
              ice: dict) -> bool:
        """The step onto thin ice (cracked before) that dropped the player to the floor below (WP7.78, item 69:
        ``Task``-free ``warphole`` of Icefall Cave 1F's script, which lands on the same tile of the map below): that
        tile is kept as a one-way way out that led there, counted as any exit. ``ice``: the last reading's
        ``TileMap.ice``. Before, the fall was a plain change of map and "no way you have used" reached the part below
        (Terra T18977: ten more tries at other ice)."""
        if direction is None:
            return False
        dx, dy = DIRECTIONS[direction]
        tile = (last[1] + dx, last[2] + dy)
        if tile != landed or ice.get(tile) not in (THIN_ICE, CRACKED_ICE):
            return False
        e = m.exits.get(tile)
        if e is None or e.kind != K_ENTRANCE:
            e = m.exits[tile] = Exit(K_ENTRANCE, BROKEN_ICE)
        e.used, e.leads_to, e.leads_key = True, to, to_key
        e.passed(self.acts)
        return True

    def _edge_tile(self, m: MapMemory, side: str, to_key: str | None, at: tuple[int, int] | None) -> tuple[int, int] | None:
        """The tile of ``m``'s edge ``side`` a step over which ends on ``at`` of map ``to_key`` (the ROM's connection),
        or None: for a crossing whose last reading was not on the edge (WP7.78, item 55: Route 17's slope is ridden up
        over the edge in one press, so its north edge was never listed, Terra T18032 to T18078)."""
        if self.parts is None or to_key is None or at is None:
            return None
        row = {"up": 0, "down": m.height - 1, "left": 0, "right": m.width - 1}[side]
        tiles = [(x, row) for x in range(m.width)] if side in ("up", "down") else [(row, y) for y in range(m.height)]
        return next((t for t in tiles if self.parts.arrival(m.key, t, K_EDGE, side) == (to_key, tuple(at))), None)

    def _depart(self, m: MapMemory, x: int, y: int, direction: str | None, to: str, to_key: str | None = None,
                at: tuple[int, int] | None = None) -> None:
        """Mark the exit of ``m`` the player just left through, if one matches. ``at``: where they stand now."""
        if direction is None:
            return
        dx, dy = DIRECTIONS[direction]
        here = m.exits.get((x, y))
        ahead = m.exits.get((x + dx, y + dy))
        on_edge = {"up": y == 0, "down": y == m.height - 1, "left": x == 0, "right": x == m.width - 1}[direction]
        chosen = None
        if here is not None and here.kind in (K_MAT, K_STAIRS, K_EDGE) and here.direction == direction:
            chosen = here
        elif ahead is not None and (ahead.kind == K_ENTRANCE or (ahead.kind == K_DOOR and direction == "up")):
            chosen = ahead
        elif on_edge and m.inside(x, y):
            chosen = m.exits.setdefault((x, y), Exit(K_EDGE, direction))
        elif (edge := self._edge_tile(m, direction, to_key, at)) is not None:
            chosen = m.exits.setdefault(edge, Exit(K_EDGE, direction))
        if chosen is not None:
            chosen.used = True
            chosen.leads_to = to
            chosen.leads_key = to_key
            chosen.passed(self.acts)

    def _read_sign(self, m: MapMemory, sign: SignReading | None) -> None:
        """Record a sign the first time it is read, with the start of its text over the boxes
        it takes (the boxes come one reading after another while it is read), and count each
        reading when it ends (WP7.21, "Signs read again")."""
        if sign is None or not sign.text or not m.inside(sign.x, sign.y):
            self._end_sign()
            return
        here = (m.key, sign.x, sign.y)
        if self._reading is not None and self._reading[:3] == here:
            if sign.text not in self._sign_pages:
                self._sign_pages.append(sign.text)
                self._sign_boxes.append(sign.lines or (sign.text,))
                if self._sign == here:
                    m.signs[(sign.x, sign.y)] = _sign_text(_sign_boxes(self._sign_boxes))
            return
        self._end_sign()
        start = _sign_text(sign.text).removesuffix("...")
        twin = next(((sign.x + dx, sign.y + dy) for dx, dy in DIRECTIONS.values()
                     if m.signs.get((sign.x + dx, sign.y + dy), "").startswith(start)), None)
        home = (sign.x, sign.y) if (sign.x, sign.y) in m.signs or twin is None else twin
        self._reading, self._sign_pages, self._sign_boxes = (*here, home), [sign.text], [sign.lines or (sign.text,)]
        if (sign.x, sign.y) in m.signs or twin:   # read before (or its other half: a sign two tiles wide)
            return                                # keep what was recorded then
        self._sign = here
        m.signs[(sign.x, sign.y)] = _sign_text(sign.text)

    def _end_sign(self) -> None:
        """The sign reading going on (if any) has ended: count it, and compare its text with the
        reading before (``SignReads``)."""
        reading, pages = self._reading, self._sign_pages
        self._reading, self._sign, self._sign_pages, self._sign_boxes = None, None, [], []
        if reading is None or not pages:
            return
        key, _, _, home = reading
        m = self.maps.get(key)
        if m is None:
            return
        # A box read while still printing is the start of the same box read later: keep the whole one.
        whole = [p for p in pages if not any(q != p and q.startswith(p) for q in pages)]
        said = _digest("\n".join(whole))
        r = m.sign_reads.setdefault(home, SignReads())
        r.reads += 1
        r.same = r.same + 1 if said == r.said else 1
        r.said = said
        self.signs_done.append((key, home, r.same, tuple(reading[1:3])))

    def walk_answer(self, key: str, action: str, answer: str | None) -> int:
        """Count a walk_to or go_to sent on map ``key`` (``action``, as the model sends it) that pressed
        nothing and failed with ``answer`` (the result's words), or forget it when ``answer`` is None (it
        pressed something or got there). Returns how many times in a row before this one it got the same
        answer here (0: a new answer); counted like sign readings, in a row and with no clock (WP7.39).
        Without a memory of the map: 0, and nothing is kept."""
        m = self.maps.get(key)
        if m is None:
            return 0
        if answer is None:
            m.walk_answers.pop(action, None)
            return 0
        last, times = m.walk_answers.get(action, (None, 0))
        same = times if last == answer else 0
        m.walk_answers[action] = (answer, same + 1)
        return same

    def sign_read(self, key: str, tile: tuple[int, int]) -> str | None:
        """The text kept of the sign on ``tile`` of map ``key`` when the player has read it (any tile of it: a sign two
        tiles wide is one sign), as "Signs read here" gives it; None when it was never read (the app's first game, item
        7: "Press A while facing it to read it" of a sign read twice already)."""
        m = self.maps.get(key)
        if m is None or not m.signs:
            return None
        for t in [tuple(tile), *m.sign_group(tuple(tile))]:
            if t in m.signs:
                return m.signs[t]
        return None

    def same_sign_note(self) -> str | None:
        """For the last sign reading that ended since ``begin_act``, when it showed the same text as
        more than ``SAME_SIGN_TIMES`` readings in a row before it: "The sign at (4,7) showed the
        same text as the last 2 times you read it ("RED's house")." (WP7.21), else None."""
        if not self.signs_done:
            return None
        key, home, same, (x, y) = self.signs_done[-1]
        if same <= SAME_SIGN_TIMES:
            return None
        m = self.maps.get(key)
        # The tile read, not the tile its text is kept by: a sign two tiles wide is one sign (WP7.42, T1087:
        # read at (11,5), told "The sign at (10,5) showed the same text").
        text = m.signs.get(home) if m is not None else None
        quote = f' ("{_sign_text(text.removesuffix("..."), MAP_SIGN_CHARS)}")' if text else ""
        return f"The sign at ({x},{y}) showed the same text as the last {same - 1} times you read it{quote}."

    def _bumped(self, m: MapMemory, x: int, y: int, direction: str) -> None:
        """The player stands at (x, y) facing ``direction`` on the same tile as at the reading
        before, and either pressed that way or a text box is up: an exit that way (the door or
        stairs ahead, or the mat, side stairs or map edge underfoot with that direction) was
        tried and did not take the player anywhere. Every press is held long enough to turn and
        step (``PRESS_HOLD_FRAMES``), so a press that leaves the player in place, facing its
        way, was stopped there; and a message that comes up while the player stands at an exit
        facing it is what stopped the player there (in Viridian City a step onto the tile below
        one door starts a message and the game walks the player back). Arriving through an exit
        never counts: the player then faces away from it, and the position is new."""
        dx, dy = DIRECTIONS[direction]
        here = m.exits.get((x, y))
        ahead = m.exits.get((x + dx, y + dy))
        if here is not None and here.kind in (K_MAT, K_STAIRS, K_EDGE) and here.direction == direction:
            here.tried = True
        elif ahead is not None and (ahead.kind == K_ENTRANCE or (ahead.kind == K_DOOR and direction == "up")):
            ahead.tried = True

    # --- stops (WP7.13, WP7.18, WP7.19) ----------------------------------------------------

    def _stopped(self, m: MapMemory, t: tuple[int, int], text: str | None) -> None:
        """A step onto ``t`` of ``m`` started a message by itself (``text``, the box on screen): one
        more time in a row when the tile last showed the same message, else the first."""
        words = _sign_text(" ".join(text.split())) if text and text.strip() else None
        info = m.stop_info.get(t)
        if t in m.stops and info is not None and info.text == words:
            info.times += 1
        else:
            m.stop_info[t] = StopInfo(words, 1)
        m.stops[t] = self.acts
        if self._watch is not None:
            self._take_watch(m, t, first=True)

    def record_stop(self, key: str, tile: tuple[int, int], text: str, times: int,
                    behind: Iterable[tuple[int, int]] = (),
                    watch: Callable[[str, tuple[int, int]], tuple[dict[int, int], bool] | None] | None = None) -> None:
        """Put a stop into the memory of map ``key`` as meeting it ``times`` times in a row in the act going on
        would have (``_stopped``): its message ``text`` as the box showed it, the tiles found past it, and with
        ``watch`` what decides it, read now (WP7.54; for a bench save made by hand, ``tools/bench.py``
        ``Recipe.stops``). The map must be in the memory already."""
        m = self.maps[key]
        t = (int(tile[0]), int(tile[1]))
        m.stop_info[t] = StopInfo(_sign_text(" ".join(text.split())), int(times), {(int(x), int(y)) for x, y in behind})
        m.stops[t] = self.acts
        if watch is not None:
            saved, self._watch = self._watch, watch
            try:
                self._take_watch(m, t, first=True)
            finally:
                self._watch = saved

    def _take_watch(self, m: MapMemory, t: tuple[int, int], first: bool) -> tuple[dict[int, int], bool] | None:
        """Read what decides the stop at ``t`` of ``m`` now and keep it in ``m.stop_watch`` (WP7.54); returns
        the reading. On the ``first`` reading, a stop no coord event at its tile fires for now is not that
        event's: nothing readable decides it (None, the story rule)."""
        now = self._watch(m.key, t)
        if now is None or (first and not now[1]):
            m.stop_watch[t] = None
        else:
            m.stop_watch[t] = dict(now[0])
        return now

    def _check_stops(self, story_moved: bool) -> None:
        """Forget the stops whose deciding flags and vars changed (WP7.54, "Stops that hold, second version"),
        and those nothing readable decides when the story moved on. A stop met in the act going on has its
        values taken again instead: its own scene may still be setting them. One that turns everybody back as
        things stand now (``_read_shut``) is never forgotten here (WP7.83)."""
        watch = self._watch
        self._read_shut()
        for o in self.maps.values():
            shut = self.shut_stops.get(o.key, ())
            for t in list(o.stops):
                if t in shut:
                    if watch is not None:
                        self._take_watch(o, t, first=True)
                    continue
                if watch is None or (t in o.stop_watch and o.stop_watch[t] is None):
                    if story_moved:
                        _drop_stop(o, t)
                    continue
                if t not in o.stop_watch:          # met without a reader, or a memory saved before WP7.54
                    if self._take_watch(o, t, first=True) is None or o.stop_watch[t] is None:
                        if story_moved:
                            _drop_stop(o, t)
                    continue
                if o.stops[t] == self.acts:
                    self._take_watch(o, t, first=False)
                    continue
                now = watch(o.key, t)
                if now is None:                    # cannot happen for a ROM's coord event; the story rule then
                    o.stop_watch[t] = None
                    if story_moved:
                        _drop_stop(o, t)
                elif now[0] != o.stop_watch[t] or not now[1]:
                    _drop_stop(o, t)               # what decides it changed, or its event no longer fires

    def _read_shut(self) -> None:
        """Which of the stops met turn everybody back as the story stands now (``stopwatch.turns_back``), and the ground
        past them (``PartsBook.past``), WP7.83. Such a stop holds at one meeting and for as long as that is so; the ways
        out on that ground are no way for ``PlaceGuide`` while the player is on the other side. Without a reader that
        can tell (a lag frame, made-up stops) what was read last stands."""
        closed = getattr(self._watch, "closed", None)
        if closed is None:
            return
        self.shut_stops, self.shut_ground = {}, {}
        for o in self.maps.values():
            found = {t: to for t in o.stops if (to := closed(o.key, t))}
            if not found:
                continue
            self.shut_stops[o.key] = found
            if self.parts is None or not hasattr(self.parts, "past"):
                continue
            memo = (o.key, frozenset(found), self.parts.version)
            if memo not in self._shut_memo:
                if len(self._shut_memo) > MAX_SHUT_MEMO:
                    self._shut_memo.clear()
                rows = []
                for row in _rows(set(found)):
                    front = sorted({u for t in row for u in found[t]}, key=lambda u: (u[1], u[0]))
                    past = self.parts.past(o.key, frozenset(row), front)
                    if past:
                        rows.append((frozenset(row), past, front[0]))
                self._shut_memo[memo] = rows
            rows = self._shut_memo[memo]
            if rows:
                self.shut_ground[o.key] = rows
        here = self._last[0] if self._last is not None else None
        if here not in self.maps:
            return
        for key, rows in self.shut_ground.items():
            m = self.maps[key]
            for i, (row, past, _) in enumerate(rows):
                if not _parts.past_reached(self, here, key, i):
                    for t in row:
                        if t in m.stop_info:
                            m.stop_info[t].behind |= past

    def past_shut(self, key: str, tile: tuple[int, int]) -> int | None:
        """The row of ``shut_ground[key]`` that ``tile`` lies past, or None (WP7.83)."""
        return next((i for i, (_, past, _f) in enumerate(self.shut_ground.get(key, ())) if tuple(tile) in past), None)

    def _stop_active(self, m: MapMemory, t: tuple[int, int]) -> bool:
        """The stop at ``t`` is in force: it turns everybody back as things stand (WP7.83), or it was met ``FIRM_STOP_TIMES`` times with the same message (it
        holds until the player stands free on it or the story moves on), or within ``STOP_ACTS``."""
        if t not in m.stops:
            return False
        if t in self.shut_stops.get(m.key, ()):
            return True
        info = m.stop_info.get(t)
        return (info is not None and info.times >= FIRM_STOP_TIMES) or self.acts - m.stops[t] < STOP_ACTS

    def active_stops(self, key: str) -> list[tuple[int, int]]:
        """The tiles of map ``key`` where a stop is in force (``_stop_active``), in reading order: for
        a walk that should go around them."""
        m = self.maps.get(key)
        if m is None:
            return []
        return sorted((t for t in m.stops if self._stop_active(m, t)), key=lambda p: (p[1], p[0]))

    def stop_words(self, key: str, stop: tuple[int, int]) -> str:
        """What stopped the player at ``stop`` of map ``key``, in the words of the explored text
        (``by "I absolutely forbid you from going through here!" (2 times, last 3 turns ago)``), for
        the walk that could only cross it (``actions.py``, WP7.20)."""
        m = self.maps.get(key)
        if m is None:
            return "by a message"
        return _StopSay(self, m).about(stop)

    def _stop_ways(self, m: MapMemory, ways: Distances) -> "_StopWays":
        """``ways`` with the stops in force that it reaches closed (kept while ``ways`` and the stops
        stay the same), and what lies past each such stop added to its ``StopInfo.behind``."""
        active = self.active_stops(m.key) if ways.terrain is not None else []
        stops = sorted((t for t in active if ways.tiles.get(t)), key=lambda t: (ways.tiles[t][0][0], t[1], t[0]))
        c = self._stop_cache
        if c is not None and c[0] is ways and c[1] == stops:
            sw = c[2]
        else:
            if self._graph is None or self._graph[0] is not ways.terrain:
                self._graph = (ways.terrain, {})
            sw = _StopWays(m, ways, stops, self._graph[1])
            for t in sw.stops:
                info = m.stop_info.setdefault(t, StopInfo())
                info.behind |= sw.behind(t)
            self._stop_cache = (ways, stops, sw)
        sw.past = {t: m.stop_info[t].behind for t in active if t in m.stop_info and m.stop_info[t].behind}
        return sw

    def _clean_reach(self, m: MapMemory) -> None:
        """Take off ``reach``, once per map and session, the tiles no walk ends on (``PartsBook.no_stop``) that the
        player never stood on: a memory saved before WP7.82 counted the sea beside Routes 17 and 18 and before WP7.63's
        planner model the whole slope of Cycling Road as reached, and until the next visit there "the west side has not
        been seen", a side only such tiles show, went on being named from other places (WP7.83, item 104: 59 of Route
        17's 2,857 tiles and 190 of Route 18's 401 are ground one can stop on)."""
        if m.key in self._reach_clean:
            return
        self._reach_clean.add(m.key)
        if self.parts is None or not hasattr(self.parts, "no_stop") or not (m.reach or m.reach_earlier):
            return
        wrong = self.parts.no_stop(m.key) - m.stood
        m.reach -= wrong
        m.reach_earlier -= wrong

    def _past_stops(self, m: MapMemory) -> tuple[set[tuple[int, int]], set[tuple[int, int]]]:
        """For a place the player is not in: (the tiles the planner reached there only past a stop in
        force, with the stop's own tile, the rest of the tiles it reached), from the last readings there."""
        self._clean_reach(m)
        behind: set[tuple[int, int]] = set()
        for t, info in m.stop_info.items():
            if self._stop_active(m, t):
                # the stop's own tile too: nobody stands there free while the stop holds, and a door used from
                # it (the Viridian Gym's (36,10), used from the stop (36,11)) had stayed "not used" in the texts
                # of other places for hundreds of turns (Dec 5, 2026, bench M1)
                behind |= info.behind | {t}
        return behind, m.reach - behind

    def _far_sides_part(self, m: MapMemory, far: list[str], at: tuple[int, int]) -> str:
        """For the sides no walk from here brings into view, of a place spoken of as parts (WP7.55): another known
        part whose ground does, nearest by the ways used, as "; from the east part they come into view: the east
        part is 2 exits away by ways you have used"; "" when there is none. Cerulean City's south and east read
        only "(no way found from here)" while its back yard, through House 2, showed both."""
        book = self.parts
        mp = book.shown(m, m.key) if book is not None else None
        if mp is None:
            return ""
        mine = mp.near(at)
        found = _parts._guide(self).reached_parts(m.key).get(m.key, {})
        best = None
        for p in book.known(m, m.key):
            if p == mine:
                continue
            shows = [s for s in far if s in _sides_in_view(m, book.ground_of(m.key, p))]
            if shows:
                n = found.get(p)
                rank = (n is None, n or 0, -len(shows), p)
                if best is None or rank < best[0]:
                    best = (rank, p, shows, n)
        if best is None:
            return ""
        _, p, shows, n = best
        word = mp.parts[p].word
        they = "it comes" if len(far) == 1 else ("they come" if len(shows) == len(far)
                                                  else f"the {_and([SIDE_WORDS[s] for s in shows])} come"
                                                  if len(shows) > 1 else f"the {SIDE_WORDS[shows[0]]} comes")
        return f"; from the {word} {they} into view: {_parts.reach_words(word, n)}"

    def _sealed(self, key: str, tile: tuple[int, int]) -> bool:
        """``tile`` of map ``key`` lies on ground nothing leads to (``PartsBook.sealed``, WP7.82)."""
        return self.parts is not None and hasattr(self.parts, "sealed") and self.parts.sealed(key, tile)

    def unseeable(self, m: MapMemory) -> set[str]:
        """The sides of ``m`` where no map connects whose end no ground of the place brings on screen, stood in or not
        (the ROM's ground, objects left out): nobody ever sees that row, and there is nothing to say of it (WP7.78, item
        71: "Not seen yet: how far this place goes to the north and south (no way found from here)" on all 57 prompts of
        Six Island, Terra T21137 to T22110, and the goal "Explore the unseen areas of Six Island" made of it)."""
        sides = [s for s in SIDES if s in m.closed and s not in m.edges]
        if not sides or self.parts is None:
            return set()
        blank = self.blank_sides(m)
        sides = [s for s in sides if s not in blank]
        if not sides:
            return blank
        mp = self.parts.ground(m.key) or self.parts.raw(m.key)
        if mp is None or not mp.parts:
            return blank
        seen = set().union(*(_sides_in_view(m, p.tiles - self.parts.sealed_tiles(m.key)) for p in mp.parts))
        return blank | {s for s in sides if s not in seen}

    def blank_sides(self, m: MapMemory) -> set[str]:
        """The sides of ``m`` where no map connects and whose last rows were never on screen, once everything there is in
        the place was: all its ground and every tile the game puts something on (``PartsBook.anything``). Only walls are
        left there, and whoever saw the place whole needs no look at them. The target never names such a side; the lists did
        until WP7.83 (item 105): row 13 of the Celadon Department Store's roof, a wall under four rows of wall, was "the
        south not seen" after Terra had seen all of the floor, and it went back twice for it (T25940, T26072 to T26085,
        about 25 turns). While anything of the place is unseen nothing is left out: that would tell what the player has
        not found out."""
        sides = {s for s in SIDES if s in m.closed and s not in m.edges}
        if not sides or self.parts is None or not hasattr(self.parts, "anything"):
            return set()
        sig = (len(m.seen), self.parts.version)
        memo = self._blank_memo.get(m.key)
        if memo is None or memo[0] != sig:
            there = self.parts.anything(m.key)
            memo = self._blank_memo[m.key] = (sig, there is not None and all(t in m.seen for t in there if m.inside(*t)))
        return sides if memo[1] else set()

    # --- ground that changed, and part names given no more (WP7.71) -----------------------------

    def _moved_back(self, key: str, word: str, was: tuple[int, int], now: tuple[int, int]) -> None:
        self.moved_back = [r for r in self.moved_back if self.acts - r[4] <= MOVED_BACK_ACTS and r[3] != was]
        self.moved_back.append((key, word, was, now, self.acts))

    def moved_back_lines(self, key: str) -> list[str]:
        """"The boulder you last saw at (12,19) is at (7,18) now." for each boulder of map ``key`` seen elsewhere on
        arriving there, within ``MOVED_BACK_ACTS`` acts of that arrival (WP7.71: Victory Road's boulders, pushed onto a
        switch, are back where they started when the player comes back; the texts had said only which tiles were
        blocked now)."""
        return [f"The {word} you last saw at ({a[0]},{a[1]}) is at ({b[0]},{b[1]}) now."
                for k, word, a, b, act in self.moved_back if k == key and self.acts - act <= MOVED_BACK_ACTS]

    def _note_region(self, m: MapMemory, x: int, y: int) -> None:
        """The player stands on (x, y) of ``m``: the part of the moment around them is ground walked now."""
        raw = self.parts.raw(m.key)
        if raw is None:
            return
        p = raw.part_of((x, y))
        if p is None:
            p = raw.near((x, y))
        if p is None:
            return
        tiles = raw.parts[p].tiles
        regions = self._regions_of(m.key)
        if regions and regions[-1][0] is tiles:
            regions[-1][1] = self.acts
            return
        # WP7.77: what an earlier reading joined, a later one that holds all of it but a few tiles (fewer than a part
        # has: the tiles a pushed boulder stands on or closes off) says too, and later. Each push had counted as new
        # ground, and four pushes forgot the ground walked with Victory Road 1F's barrier open (432 of Luna's 483
        # prompts there, T45687 to T46622, said only "no way you have used reaches the north part").
        few = _parts.MIN_PART_TILES
        regions[:] = [r for r in regions if len(r[0] - tiles) >= few]
        regions.append([tiles, self.acts])
        while len(regions) > MAX_REGIONS:
            # the oldest one another holds (it joins nothing that other does not), else the oldest
            i = next((i for i, r in enumerate(regions[:-1])
                      if any(o is not r and len(r[0] - o[0]) < few for o in regions)), 0)
            del regions[i]

    def _regions_of(self, key: str) -> list[list[Any]]:
        """``regions[key]``, with entries saved as a tile (the part there when saved) read back from the parts now
        (the state saved with them is the one loaded)."""
        regions = self.regions.setdefault(key, [])
        if any(not isinstance(r[0], frozenset) for r in regions):
            raw = self.parts.raw(key) if self.parts is not None and hasattr(self.parts, "raw") else None
            kept = []
            for tiles, act in regions:
                if not isinstance(tiles, frozenset):
                    p = raw.part_of(tuple(tiles)) if raw is not None else None
                    if p is None:
                        continue
                    tiles = raw.parts[p].tiles
                kept.append([tiles, act])
            regions[:] = kept
        return regions

    def walked_joined(self, key: str, here: frozenset, there: frozenset) -> int | None:
        """The act of the last reading in which the ground the player could walk on map ``key`` held tiles of both
        ``here`` and ``there`` (two parts now), when the player has stood in ``there``; else None. The ground (or what
        stood on it) has changed since: the switches of the Pokémon Mansion, a tree cut that stands again."""
        m = self.maps.get(key)
        if m is None or there.isdisjoint(m.stood):
            return None
        best = None
        for tiles, act in self._regions_of(key):
            if not tiles.isdisjoint(here) and not tiles.isdisjoint(there):
                best = act if best is None else max(best, act)
        return best

    def _note_labels(self, key: str) -> None:
        """Keep the part names the texts give: of map ``key`` at every reading, of every map when the objects or the
        blocks the parts come from changed (``PartsBook.version``). A name given before and no more, or now given
        to ground mostly elsewhere, is ``retired``; a name given again is not."""
        book = self.parts
        version = book.version
        keys = list(self.maps) if version != self._labels_version else [key]
        self._labels_version = version
        for k in keys:
            m = self.maps.get(k)
            if m is None:
                continue
            mp = book.shown(m, k)
            now = {mp.parts[p].word: mp.parts[p].tiles for p in book.known(m, k)} if mp is not None else {}
            before = self._labels.get(k)
            self._labels[k] = now
            for word, tiles in (before or {}).items():
                cur = now.get(word)
                if cur is tiles or (cur is not None and len(cur & tiles) * 2 > len(tiles)):
                    continue
                self.retired[_parts.part_name(m.name, word)] = (k, tiles, self.acts)
            for word in now:
                self.retired.pop(_parts.part_name(m.name, word), None)
        if len(self.retired) > MAX_RETIRED:
            for name in sorted(self.retired, key=lambda n: self.retired[n][2])[:len(self.retired) - MAX_RETIRED]:
                del self.retired[name]

    def _keep_other_parts(self, m: MapMemory, fresh: set[tuple[int, int]]) -> None:
        """Before ``reach`` takes in the reading ``fresh``: of a place of several parts, keep in
        ``reach_earlier`` what was reached in the parts ``fresh`` does not touch (WP7.50)."""
        mp = self.parts.of(m.key) if self.parts is not None else None
        if mp is None or not mp.many:
            return
        touched = {mp.near(t) for t in fresh}
        old = m.reach_earlier if m.reach_visit == m.visit else m.reach | m.reach_earlier
        m.reach_earlier = {t for t in old if (p := mp.near(t)) is not None and p not in touched}

    def _counters(self, o: MapMemory) -> frozenset[tuple[int, int]] | None:
        """The counter tiles of place ``o`` (``PartsBook.counters``, from the ROM), or None when not known (no
        parts book, made-up parts): then a person two tiles from a tile reached counts as reached, as before
        WP7.67."""
        return self.parts.counters(o.key) if self.parts is not None else None

    def _reach_of(self, o: MapMemory, part: int | None) -> set[tuple[int, int]] | None:
        """The tiles the planner reached in place ``o`` on the latest visit there (``reach``, and of a place
        of several parts ``reach_earlier``), for the texts of other places (WP7.50); None when nothing is
        known of it (a memory saved before WP7.13, or ``part`` not reached on any visit since WP7.50): then
        nothing is left out for want of a walk."""
        self._clean_reach(o)
        tiles = o.reach | o.reach_earlier
        if not tiles:
            return None
        if part is not None:
            mp = self.parts.of(o.key)
            if not any(mp.near(t) == part for t in tiles):
                return None
        return tiles

    def _arrive(self, m: MapMemory, warp: tuple[int, int] | None = None) -> None:
        """The first reading on the map arrived in with the field on screen: the exit the player came in
        by is marked passed. ``warp``: the tile of the warp the game put the player on (``PeopleReading.arrival``),
        which is that exit when the player is no longer on or just below it but within ``ARRIVAL_REACH``
        steps of it (WP7.39: the game steps the player off side stairs before the first settled reading;
        the reach keeps a position the game jumped to, a state loaded without ``forget_position``, from
        being credited to the last warp)."""
        _, x, y, came_from, direction, came_key = self._arrival
        self._arrival = None
        if not came_from:
            return
        found = m.exits.get((x, y))
        if found is None and (x, y - 1) in m.exits and m.exits[(x, y - 1)].kind == K_DOOR:
            found = m.exits[(x, y - 1)]       # out of a door the player steps off it, downwards
        if found is None and warp is not None and warp in m.exits \
                and abs(warp[0] - x) + abs(warp[1] - y) <= ARRIVAL_REACH:
            found = m.exits[warp]
        if found is None and direction is not None:
            side = OPPOSITE[direction]
            on_edge = {"up": y == 0, "down": y == m.height - 1, "left": x == 0, "right": x == m.width - 1}[side]
            if on_edge and m.inside(x, y):
                found = m.exits.setdefault((x, y), Exit(K_EDGE, side))
            elif came_key is not None and self.parts is not None:
                # carried on from the edge (a slope, a current): the tile the edge left leads onto (WP7.78, item 55)
                o = self.maps.get(came_key)
                left = max((t for t, e in o.exits.items() if e.kind == K_EDGE and e.direction == direction and e.used
                            and e.leads_key == m.key and e.passes and e.passes[-1] == self.acts), default=None) if o else None
                there = self.parts.arrival(came_key, left, K_EDGE, direction) if left is not None else None
                if there is not None and there[0] == m.key:
                    found = m.exits.setdefault(there[1], Exit(K_EDGE, side))
        if found is not None:
            found.passed(self.acts)
            ch = self._change
            if ch is not None and ch.dest == m.key and ch.act == self.acts and found.kind != K_EDGE:
                tile = next(t for t, e in m.exits.items() if e is found)
                ch.door = (tile, found.kind)
            self._came(m, next(t for t, e in m.exits.items() if e is found), found, came_from, came_key)

    def _came(self, m: MapMemory, tile: tuple[int, int], e: Exit, name: str, key: str | None) -> None:
        """The player arrived on the exit ``e`` (at ``tile`` of ``m``) from the place ``name``: kept as the way back
        there (``came_from``), unless the ROM's warp at ``tile`` leads to another map (item 66: Terra took the mats
        of Lost Cave it arrived on for the way back on every turn in Rooms 4 to 6, T20293-20370)."""
        if self._leads_back(m.key, tile, e, key):
            if e.came_from is None:
                e.came_from, e.came_key = name, key
        elif e.arrived_from is None:
            e.arrived_from, e.arrived_key = name, key

    def _leads_back(self, key: str, tile: tuple[int, int], e: Exit, came_key: str | None) -> bool:
        """False only when the ROM's warp of exit ``e`` leads to a map other than ``came_key``. (The map alone
        tells: no warp of the game that the player can arrive on leads back to the same map by another way.)"""
        if e.kind == K_EDGE or came_key is None or self.parts is None or not hasattr(self.parts, "warp_to"):
            return True
        to = self.parts.warp_to(key, tile)
        return to is None or to == came_key

    def _sort_arrivals(self) -> None:
        """A memory saved before WP7.78 kept every exit arrived on as the way back: those that lead elsewhere
        are moved to ``arrived_from``."""
        for m in self.maps.values():
            for t, e in m.exits.items():
                if e.came_from is not None and not self._leads_back(m.key, t, e, e.came_key):
                    e.arrived_from, e.arrived_key = e.came_from, e.came_key
                    e.came_from = e.came_key = None

    # --- rendering -----------------------------------------------------------------

    def _unbroken_ice(self, m: MapMemory, x: int, y: int, ways: Distances | None) -> list[str]:
        """``Thin ice seen here with no fall through it on record: (8,3); (15,5), no way found from here.`` (item 147):
        the thin or cracked ice of the current place that has been on screen and is no exit yet, only for a player who
        has fallen through ice before (what it does is theirs to find out). Terra fell into Icefall Cave B1F's west
        part 70 times through the same five tiles, the only ones the exit list named, and gave the cave up: "the
        available thin-ice routes have repeatedly led to the same area" (T30575)."""
        terrain = getattr(ways, "terrain", None)
        if terrain is None or not any(e.direction == BROKEN_ICE for o in self.maps.values() for e in o.exits.values()):
            return []
        found = sorted((t for t in m.seen if t not in m.exits and terrain.ice(*t) in (THIN_ICE, CRACKED_ICE)),
                       key=lambda t: (t[1], t[0]))
        if not found:
            return []
        words = []
        for t in found[:MAX_EXITS]:
            mark = _way_mark(ways.way(t), abs(t[0] - x) + abs(t[1] - y))
            words.append(f"({t[0]},{t[1]})" + (f", {mark}" if mark else ""))
        more = f"; and {len(found) - MAX_EXITS} more" if len(found) > MAX_EXITS else ""
        return [f"Thin ice seen here with no fall through it on record: {'; '.join(words)}{more}."]

    def text(self, key: str, x: int, y: int, ways: Distances | None = None) -> str | None:
        """The block for the prompt while on map ``key`` at (x, y), or None if nothing of
        this map has been on screen. ``ways`` (``WayReader.read``: the planner's walks from
        where the player stands, which know the whole map) adds the marks of "Ways from here"
        in the module docstring; without it there are none."""
        m = self.maps.get(key)
        if m is None or not m.seen:
            return None
        short = _shortener(m.name)
        size, grid = _grid(m, x, y)
        lines = [f"{m.name}, one mark per {size}x{size} tiles (@ you are here, o walked, . seen, ? not seen yet):"]
        lines += grid
        lines += _parts.place_lines(self, key, x, y)          # a place of several parts (WP7.43)
        lines += self.moved_back_lines(key)                    # boulders back where they started (WP7.71)
        sw = self._stop_ways(m, ways) if ways is not None else None
        say = _StopSay(self, m)
        lines += _exit_lines(m, x, y, short, sw, say, _parts.exit_where(self, key), _parts.exit_dest(self, key),
                             undone=lambda to: self.leaves.exit_words(key, to))
        lines += self._unbroken_ice(m, x, y, ways)
        lines += _people_lines(m, x, y, sw, say, self.acts)
        lines += _sign_lines(m, x, y)
        lines += _unread_sign_lines(m, x, y, sw, say)
        unseen = [s for s in ("up", "down", "left", "right") if s not in m.edges and s not in _gone_over(m)
                  and s not in self.blank_sides(m)]
        if unseen:
            # With the planner's walks, a side whose end no walk from here brings on screen says so
            # (WP7.42): Route 4 west of its rocks was told "how far this place goes to the east" on
            # every prompt of the Qwen3.8 Flash game while no walk led there.
            far = [s for s in unseen if ways is not None and s not in _sides_in_view(m, ways.tiles)]
            never = [s for s in far if s in self.unseeable(m)]       # WP7.78
            unseen, far = [s for s in unseen if s not in never], [s for s in far if s not in never]
            stopped = _stopped_sides(m, sw, [s for s in unseen if s not in far]) if sw is not None else {}
            near = [SIDE_WORDS[s] for s in unseen if s not in far and s not in stopped]
            words = f"to the {_and(near)}" if near else ""
            for stop in sorted(set(stopped.values()), key=lambda t: (t[1], t[0])):        # WP7.76
                sides = [SIDE_WORDS[s] for s in unseen if stopped.get(s) == stop]
                words += (", and " if words else "") + f"to the {_and(sides)} ({say(stop)})"
            if far:
                # WP7.95 (item 171): the ends lie past every tile a walk reaches, not "no way found" to the place
                words += ((", and " if words else "") + f"to the {_and([SIDE_WORDS[s] for s in far])} (beyond anything a "
                          f"walk reaches here{self._far_sides_part(m, far, (x, y))})")
            if words:
                lines.append(f"Not seen yet: how far this place goes {words}.")
        others = sorted((o for o in self.maps.values() if o.key != key), key=lambda o: -o.visit)
        if others:
            parts = []
            every = [(o, p) for o in others for p in _parts.units(self, o)]     # each part of one (WP7.43)
            for o, part in every[:MAX_OTHER_MAPS]:
                inside = _parts.inside(self, o, part)
                past = _Past(*self._past_stops(o), self._reach_of(o, part), self._counters(o))
                unused = [g for g in _groups(o) if g.untried and not past.exit(g)
                          and (inside is None or inside(g.kind, g.tiles[0]))]
                if unused:
                    shown = ", ".join(g.label() for g in unused[:MAX_OTHER_EXITS])
                    more = f" and {len(unused) - MAX_OTHER_EXITS} more" if len(unused) > MAX_OTHER_EXITS else ""
                    shown += more
                else:
                    shown = self._left_words(o, part, past)
                waiting = sum(1 for p in o.people.values()
                              if not p.gone and p.waiting and p.category != "thing" and not past.tile((p.x, p.y))
                              and (inside is None or inside(None, (p.x, p.y))))
                if waiting:
                    shown += f"; {waiting} {'person' if waiting == 1 else 'people'} not talked to"
                if part is None:
                    parts.append(f"{short(o.name)} ({shown})")
                else:
                    reached = _parts.unit_hops(self, key, o, part)
                    # a part the player stood in whose way has closed since is not "not reached" (item 121: Luna
                    # T55190, Victory Road 3F 83 turns after standing there, the gates below shut again)
                    been = _parts.stood_in(self, o.key, part)
                    far = ("" if reached is not None else f"; {BEEN_THERE}" if been
                           else "; not reached by any way you have used")
                    parts.append(f"{_parts.unit_name(self, o, part, short)[:-1]}: {shown}{far})")
            rest = [_parts.unit_name(self, o, p, short) for o, p in every[MAX_OTHER_MAPS:]]
            lines.append("Other places you have been, latest first, with the exits seen there but not used yet: "
                         + "; ".join(parts) + _other_names(rest, short) + ".")
        return "\n".join(lines)

    def _left_words(self, o: MapMemory, part: int | None, past: "_Past") -> str:
        """The words of the "Other places" line for a place (or part) with no exit left unused: "none" when the memory
        holds nothing more to see there, else what is left by the memory's own measures: "none; west side not
        seen" (a side whose edge line was not mostly seen, ``_edge_seen``, with more than a corner of ground not seen,
        ``_unseen_sides``, that a tile seen and reached there brings on screen, as the target judges another place) or
        "none; ground not walked there" (a patch of ground reached and never walked near, not in a room). Nothing past
        a stop counts, and with no reach known for the place, nothing does. The app's first game, item 5: "Route 22
        (none)" stood on 56 prompts of its second run after a visit of one step."""
        key = (o.key, part, len(o.seen), len(o.stood), len(o.reach), len(o.reach_earlier), len(o.edges), len(o.rim),
               len(o.exits), len(past.behind), len(past.free), o.dark)
        memo = self.__dict__.setdefault("_left_memo", {})    # never saved: other places change only on a visit
        if key not in memo:
            if len(memo) > 256:
                memo.clear()
            memo[key] = self._left_words_now(o, part, past)
        return memo[key]

    def _left_words_now(self, o: MapMemory, part: int | None, past: "_Past") -> str:
        reach = self._reach_of(o, part)
        if reach is not None:
            reach = {t for t in reach if t not in past.behind or t in past.free}
            if part is not None:
                mp = self.parts.of(o.key)
                reach = {t for t in reach if mp.part_of(t) == part}
        if not reach:       # nothing known of where a walk went there (a memory from before WP7.13): nothing to say
            return "none"
        never = self.unseeable(o) | self.blank_sides(o) | _gone_over(o)
        sides = [s for s in SIDES if s not in o.edges and s not in never and not _edge_seen(o, s)]
        stand = {t for t in reach & o.seen if (e := o.exits.get(t)) is None or e.kind == K_EDGE}
        if sides:
            # as the target judges another place (``_Finder._left_of``): unseen ground of the side, more than the
            # last tiles of a corner (``_small_side``), that a tile seen and reached there brings on screen (the
            # planner's reach alone goes past things it never saw: the tree and item ball of Viridian City's north-west)
            ground = _unseen_sides(o, reach)

            def in_view(side: str) -> bool:
                if not ground[side] or _small_side(ground[side], o):
                    return False
                win = _Window(o, ground[side])
                return any(win.count(*t) >= win.least and (not o.dark or _end_in_view(o, side, t)) for t in stand)
            sides = [s for s in sides if in_view(s)]
        if sides:
            words = _and([SIDE_WORDS[s] for s in sides])
            return f"none; {words} side{'s' if len(sides) > 1 else ''} not seen"
        if not o.indoors:
            near = _near_walked(o)
            if _patches({t for t in stand if t not in near}):
                return "none; ground not walked there"
        return "none"

    def _checked_kinds(self) -> frozenset[str]:
        """The kinds of things that stand in the way (``clue_watch.BLOCKER_THINGS``: small tree, cracked rock, boulder)
        of which the player has checked at least one, anywhere: another of them is nothing left to check (WP7.80).
        They stand again on every visit and all show one text. In Terra's game "Mt. Ember - Ruby Path 1F ...: 5 things
        not checked" was five cracked rocks, and it went back there for them twice (T22093, T22259, about 385 turns)."""
        from harness.gen3.clue_watch import BLOCKER_THINGS      # clue_watch.py imports this module
        return frozenset(p.word for m in self.maps.values() for p in m.people.values()
                         if p.category == "thing" and p.talked and p.word in BLOCKER_THINGS)

    def untried_text(self, key: str, x: int, y: int, ways: Distances | None = None,
                     ledger: dict[str, Any] | None = None) -> str | None:
        """What the memory holds as not tried yet in map ``key`` (the player at (x, y)), in at
        most three plain sentences: exits seen and neither used nor tried, people and things on
        screen once and not talked to or checked (trainers already beaten left out), and sides of
        the map the screen has never reached; signs seen and not read (WP7.12); and, when no exit,
        person or thing of this place is named, other places with something left (``_elsewhere``;
        module docstring, "Unread signs and other places"). Nearest first, at most
        ``MAX_UNTRIED_EXITS`` exits and ``MAX_UNTRIED_PEOPLE`` people (signs) of each kind named. With ``ways`` (see ``text``) only what the
        planner finds a way to is named, nearest by the way's length, with the length when it is
        long; the rest is counted as not reachable from here. None when there is nothing to name
        (or nothing of this map was on screen). Built from the same memory as ``text``, so it
        never says more than the exploration map. ``ledger`` (``LocalLedger.view``, WP7.81): the list as it is
        under ``local_ledger``, with the ledger's sentence and without "Elsewhere"."""
        m = self.maps.get(key)
        if m is None or not m.seen:
            return None
        sentences: list[str] = []
        named_any = False       # an exit, person or thing of this place is named
        groups = [g for g in _groups(m) if g.untried]
        sw = self._stop_ways(m, ways) if ways is not None else None
        stopped: dict[tuple[int, int], list[str]] = {}       # stop -> the kinds of what lies past it

        def by_way(items, way_of, order, kind):
            near, cut_off = [], 0
            for item in items:
                w, stop = sw.find(lambda d: way_of(item, d))
                if stop is not None:
                    stopped.setdefault(stop, []).append(kind)
                elif w is None:
                    cut_off += 1
                else:
                    near.append((item, w))
            near.sort(key=lambda iw: (iw[1].steps, *order(iw[0])))
            return near, cut_off

        if ways is None:
            groups.sort(key=lambda g: (_straight(g.tiles, x, y), g.tiles[0][1], g.tiles[0][0]))
            if groups:
                named = [g.untried_label() for g in groups[:MAX_UNTRIED_EXITS]]
                if len(groups) > len(named):
                    named.append(f"{len(groups) - len(named)} more further away")
                sentences.append("Not tried yet here: " + _and(named) + ".")
                named_any = True
        else:
            near, cut_off = by_way(groups, _group_way, lambda g: (g.tiles[0][1], g.tiles[0][0]), "exit")
            if near:
                named = [g.untried_label() + _untried_exit_note(w) for g, w in near[:MAX_UNTRIED_EXITS]]
                if len(near) > len(named):
                    named.append(f"{len(near) - len(named)} more further away")
                text = "Not tried yet here: " + _and(named) + "."
                if cut_off:
                    text += f" {cut_off} more cannot be reached from where you are."
                sentences.append(text)
                named_any = True
            elif cut_off:
                sentences.append(f"{cut_off} {'exit' if cut_off == 1 else 'exits'} not tried yet here "
                                 "cannot be reached from where you are.")
        known = self._checked_kinds()
        waiting = [p for p in m.people.values() if not p.gone and p.waiting and not (p.category == "thing" and p.word in known)]
        signs = [_Sign(*t) for t in m.unread_signs()]
        for category, verb in (("person", "talked to"), ("thing", "checked"), ("sign", "read")):
            if category == "sign":
                group = signs
            else:
                group = [p for p in waiting if (p.category == "thing") == (category == "thing")]
            if not group:
                continue
            cut_off = 0
            if ways is None:
                group.sort(key=lambda p: (abs(p.x - x) + abs(p.y - y), p.y, p.x))
                named = [f"{p.the} at ({p.x},{p.y})" for p in group[:MAX_UNTRIED_PEOPLE]]
                more = len(group) - len(named)
            else:
                near, cut_off = by_way(group, lambda p, d: d.way((p.x, p.y)), lambda p: (p.y, p.x), category)
                named = [f"{p.the} at ({p.x},{p.y})"
                         + _long_note(w, abs(p.x - x) + abs(p.y - y), " ({} steps from here)")
                         for p, w in near[:MAX_UNTRIED_PEOPLE]]
                more = len(near) - len(named)
            if more > 0:
                named.append(f"{more} more")
            if named:
                named_any = named_any or category != "sign"
                subject = _and(named)
                text = f"{subject[0].upper()}{subject[1:]} {'has' if len(named) == 1 else 'have'} not been {verb}."
                if cut_off:
                    text += f" {cut_off} more cannot be reached from where you are."
                sentences.append(text)
            elif cut_off:
                noun = {"person": ("person", "people"), "thing": ("thing", "things"),
                        "sign": ("sign", "signs")}[category][cut_off != 1]
                sentences.append(f"{cut_off} {noun} not {verb} yet cannot be reached from where you are.")
        left = self.left_here(key, x, y)            # WP7.79: a switch not pressed, ground closed again
        if left is not None:
            words = left.words(self.acts)
            sentences.append(words[0].upper() + words[1:] + ".")
            if not any(k == key and c == 6 and i == left.state for k, c, i, _ in self.targets_done):
                named_any = True                    # other places only once the player has left it alone (``TARGET_ACTS``)
        if ledger is not None:                      # WP7.81
            sentences += [ledger["untried"]] if ledger["untried"] else []
            named_any = True
        say = _StopSay(self, m)
        for stop, kinds in sorted(stopped.items()):
            counts = [_count(kinds.count(k), *_KIND_NOUNS[k]) for k in ("exit", "person", "thing", "sign") if k in kinds]
            sentences.append(f"The way to {_and(counts)} not tried yet was stopped at ({stop[0]},{stop[1]}) "
                             f"{say.about(stop)}.")
        unseen = [s for s in SIDES if s not in m.edges and s not in _gone_over(m) and s not in self.blank_sides(m)
                  and (ways is not None or s not in self.unseeable(m))
                  and (ways is None or s in _sides_in_view(m, ways.tiles))]   # none no walk shows (WP7.42)
        side_stops = _stopped_sides(m, sw, unseen) if sw is not None else {}
        shown = [SIDE_WORDS[s] for s in unseen if s not in side_stops]
        if shown:
            sentences.append(f"How far this place goes to the {_and(shown)} has not been seen.")
        for stop in sorted(set(side_stops.values()), key=lambda t: (t[1], t[0])):       # WP7.76
            sides = [SIDE_WORDS[s] for s in unseen if side_stops.get(s) == stop]
            sentences.append(f"How far this place goes to the {_and(sides)} has not been seen; the way there was "
                             f"stopped at ({stop[0]},{stop[1]}) {say.about(stop)}.")
        if not named_any:
            elsewhere = self._elsewhere(key, ways)
            if elsewhere:
                sentences.append(elsewhere)
        return " ".join(sentences) or None

    def _elsewhere(self, key: str, ways: Distances | None = None) -> str | None:
        """The places the player has been, other than ``key``, that still have something not tried
        (see "Elsewhere" in the module docstring), nearest first by the exits to go through over
        the ways the player has used (``places.PlaceGuide``), then latest visited; at most
        ``MAX_ELSEWHERE``. None when there is none. When no way is known to any of them the line says that once and
        calls none of them nearest (WP7.78: "Elsewhere, nearest first: in Icefall Cave - B1F (east part) (not reached by
        any way you have used)" on 22 notices of Terra's T21301 to T22300, from other islands)."""
        rows = []
        for o in self.maps.values():
            if not o.seen:
                continue
            for part in _parts.units(self, o):             # a place of several parts: each part (WP7.43)
                if o.key == key and (part is None or _parts.here_part(self, key) == part):
                    continue
                n = _parts.unit_hops(self, key, o, part)
                if o.key != key and (n is None or n > NEAR_EXITS):
                    continue        # another place is named once the player is near it again (WP7.89)
                left = _left_to_try(o, _Past(*self._past_stops(o), self._reach_of(o, part), self._counters(o)),
                                    _parts.inside(self, o, part), self.unseeable(o) | _gone_over(o),
                                    self._checked_kinds())
                if o.key == key and part is not None and ways is not None:   # sides another part shows (WP7.55)
                    view = _sides_in_view(o, self.parts.ground_of(key, part)) - _sides_in_view(o, ways.tiles)
                    unseen = [SIDE_WORDS[s] for s in SIDES if s not in o.edges and s in view]
                    if unseen:
                        left = left + [f"the {_and(unseen)} not seen"]
                if not left:
                    continue
                if n is None and _parts.shut_off(self, key, o, part):    # past a guard (WP7.83)
                    continue
                rows.append((o, part, left, n))
        if not rows:
            return None
        rows.sort(key=lambda r: (r[3] is None, r[3] or 0, -r[0].visit, r[0].key, -1 if r[1] is None else r[1]))
        short = _shortener(self.maps[key].name)
        parts = []
        unknown = rows[0][3] is None         # no way known to any of them: none is "nearest" (WP7.78)
        for o, part, left, n in rows[:MAX_ELSEWHERE]:
            if unknown:
                parts.append(f"in {_parts.unit_name(self, o, part, short)}: " + ", ".join(left))
                continue
            if part is None:
                far = "no way there known yet" if n is None else f"through {n} {'exit' if n == 1 else 'exits'}"
            else:
                far = _parts.far_words(n, n is None and _parts.stood_in(self, o.key, part))
            parts.append(f"in {_parts.unit_name(self, o, part, short)} ({far}): " + ", ".join(left))
        more = len(rows) - MAX_ELSEWHERE
        tail = f"; and {more} more {'place' if more == 1 else 'places'}" if more > 0 else ""
        head = "Elsewhere, no way there known yet (latest visited first): " if unknown else "Elsewhere, nearest first: "
        return head + "; ".join(parts) + tail + "."

    def checked_words(self, key: str, tile: tuple[int, int]) -> str | None:
        """'you checked it, and it showed "This tree looks like it can be CUT down!"' for a thing of map ``key``
        on ``tile`` (a small tree, a rock, an item ball) that the player checked and that showed a text, else None:
        for the "no way" answers that name it (WP7.67). Only what the game showed."""
        m = self.maps.get(key)
        if m is None:
            return None
        for p in sorted(m.people.values(), key=lambda p: p.word):
            if (p.x, p.y) == tuple(tile) and not p.gone and p.category == "thing" and p.talked and p.quote:
                return f'you checked it, and it showed "{p.quote}"'
        return None

    def regrown(self, key: str, tile: tuple[int, int]) -> str | None:
        """"You cut the small tree at (19,24) 81 turns ago, and it stands again." for a thing of map ``key`` on
        ``tile`` that the memory saw cut or smashed and that stands again (``cleared_words``), else None: for the
        executor's notes on what blocked a move (WP7.66)."""
        m = self.maps.get(key)
        if m is None:
            return None
        for lid, p in m.people.items():
            if (p.x, p.y) == tuple(tile):
                words = cleared_words(m, lid, self.acts)
                if words:
                    verb, rest = words.split(" it ", 1)
                    return f"{verb[:1].upper()}{verb[1:]} the {p.word} at ({p.x},{p.y}) {rest}."
        return None

    def names(self, key: str | None = None) -> dict[int, str]:
        """Local id -> ``Person.name`` of the people of map ``key`` (the map of the last reading when
        None) that have one (WP7.44): for the executor's notes on the map."""
        key = key if key is not None else self._last[0] if self._last is not None else None
        m = self.maps.get(key) if key is not None else None
        return {lid: p.name for lid, p in m.people.items() if p.name} if m is not None else {}

    def speaker_of(self, key: str, lid: int) -> str | None:
        """``LEADER BROCK (young man)`` or ``the spiky-haired boy "BLUE"``: who a person of map ``key``
        is when the memory knows a name for them (a trainer's name, or a speaker's label the game
        printed), else None (WP7.44). Never for a thing."""
        m = self.maps.get(key)
        p = m.people.get(lid) if m is not None else None
        if p is None or p.category == "thing":
            return None
        if p.name:
            return p.who
        return f'the {p.word} "{p.speaker}"' if p.speaker else None

    def said(self, key: str) -> dict[int, tuple[str | None, str | None]]:
        """Local id -> (speaker, quote) of the people and things of map ``key`` the player has
        heard something from (the text map uses ``map_notes`` since WP7.13)."""
        m = self.maps.get(key)
        if m is None:
            return {}
        return {lid: p.said_pair for lid, p in m.people.items() if p.said_pair is not None}

    # --- the memory on the text map, the exploration target, a goal's place (WP7.13) ----------

    def map_notes(self, key: str, quotes: bool = True) -> MapNotes:
        """What the memory knows of map ``key`` in the words of the text map's memory rendering
        (``tilemap.render(tm, notes)``; module docstring, "On the text map"). ``quotes`` false leaves
        out every text the game showed (signs' texts, what people said, speakers' labels): a sign
        read is then "read"."""
        m = self.maps.get(key)
        if m is None:
            return MapNotes()
        short = _shortener(m.name)
        exits: dict[tuple[int, int], tuple[str, str]] = {}
        named = _parts.exit_dest(self, key)
        for g in _groups(m):
            if g.kind == K_EDGE:
                continue
            note = _exit_note(g, short, named)
            for t in g.tiles:
                exits[t] = note
        signs: dict[tuple[int, int], str] = {}
        for t in set(m.sign_tiles) | set(m.signs):
            text = _sign_read(m, t)
            if text is None:
                signs[t] = "not read yet"
            else:
                signs[t] = f'"{_sign_text(text, MAP_SIGN_CHARS)}"' if quotes else "read"
        people = {}
        for lid, p in m.people.items():
            if p.gone:
                continue
            people[lid] = PersonNote(p.speaker if quotes else None, p.quote if quotes else None, p.state,
                                     name=p.name, trainer=p.beaten or bool(p.name))
        return MapNotes(exits=exits, signs=signs, people=people)

    def target(self, key: str, x: int, y: int, ways: Distances | None, count: bool = True) -> "Target | None":
        """The exploration target (module docstring, "The exploration target"): in map ``key`` with
        the player at (x, y) and ``ways`` the planner's walks from there, a way out not used, else a
        side of the place not seen, else ground seen and not walked, else the exit toward the nearest
        other place with one of those, else the part left of a side seen but for that part (WP7.31);
        the one given before while it holds. None when there is none
        (or ``ways`` is None: a reading between maps). Adds the tiles ``ways`` reaches to the map's
        ``reach``. ``count`` False: the line for the log of a reading where the player is not free to
        walk (a question, a menu: WP7.24), which the model is not shown; what the target keeps
        (``held``, ``targets_done``) is left as it was, so the act does not count toward ``TARGET_ACTS``."""
        if not count:
            held, done = copy.deepcopy(self.held), list(self.targets_done)
            try:
                return self.target(key, x, y, ways)
            finally:
                self.held, self.targets_done = held, done
        m = self.maps.get(key)
        if m is None or not m.seen or ways is None:
            return None
        fresh = {t for t in ways.tiles if m.inside(*t)}
        self.here_reach = (key, x, y, frozenset(fresh))
        self._clean_reach(m)
        self._keep_other_parts(m, fresh)
        if m.reach_visit == m.visit:
            m.reach |= fresh
        else:                       # the first reading of a visit replaces what earlier visits found (WP7.42)
            m.reach, m.reach_visit = fresh, m.visit
        left = self.left_here(key, x, y)
        self.targets_done = [d for d in self.targets_done if self.acts - d[3] < DONE_ACTS
                             or d[1] == 6]                # aside until something about it changes (WP7.79)
        if left is not None:
            self.targets_done = [d for d in self.targets_done if d[:2] != (key, 6) or d[2] == left.state]
        f = _Finder(self, m, x, y, ways)
        held = self.held.get(key)
        if held is not None:
            better = next((p for c in _CLASSES[:_CLASSES.index(held.cls)] if (p := f.best(c)) is not None), None)
            if better is None and held.cls == 6:      # something about it changed: its count starts again (WP7.79)
                p = f.best(6)
                if p is not None and p.ident != held.ident:
                    better = p
            if better is None and held.cls == 1 and not _edge_exit(m, held.ident):
                p = f.exit(edges_only=True)              # a map edge beats a door, stairs or mat (WP7.25)
                if p is not None:
                    better = p
            if better is None and held.cls == 2:     # a side that may lead on beats one that does not (WP7.24)
                p = f.side()
                if p is not None and p.ident != held.ident and \
                        _side_standing(f.sides(), m, p.ident) < _side_standing(f.sides(), m, held.ident):
                    better = p
            if better is None and held.cls in (2, 5):    # the same side, much nearer from here (WP7.36)
                p = f.side(of=held.ident, part=held.cls == 5)
                now = f.walk(held.tile)
                if p is not None and p.tile != held.tile and now is not None and now <= (held.walk or now) \
                        and p.steps * 2 <= now and now - p.steps >= NEARER_STEPS:
                    better = p
            if better is None and held.cls == 4:     # a place that ranks better beats it (WP7.19, WP7.24, WP7.37)
                rank = f.left_rank(held.ident)
                p = f.best(4)
                if p is not None and p.ident != held.ident and (rank is None or (f.left_rank(p.ident) or rank) < rank):
                    better = p
                elif rank is not None and (p := f.aside_better(rank)) is not None:
                    self.targets_done = [d for d in self.targets_done if d[:3] != (key, 4, p.ident)]
                    better = p
            if held.cls >= 4 and (better is None or better.cls == 6):     # the last tiles of a side here before another
                better = f.side(small=True) or better                     # place (WP7.56)
            if better is not None:
                return self._hold(key, better)
            v = self._visit
            if v is not None and v.key == key and held.last < v.began:
                held.new_visit()
            kept, why = f.keep(held)
            if kept is not None:
                held.count(self.acts, kept.steps)
                return kept.target(key)
            del self.held[key]
            seeing = held.cls in (2, 5) and held.front is not None and _front(m, held.ident) != held.front
            if why in ("unreachable", "timeout", "away") and not seeing:
                left = f.left_rank(held.ident) if held.cls == 4 else None
                done = (key, held.cls, held.ident, self.acts)
                self.targets_done.append(done)
                if why in ("timeout", "away") and held.cls == 2:
                    if not _Finder(self, m, x, y, ways).as_good_side(held.ident, _side_standing(f.sides(), m, held.ident)):
                        self.targets_done.remove(done)   # the side that leads on stays (WP7.23; a timeout too: WP7.24)
                elif why == "timeout" and not _Finder(self, m, x, y, ways).as_good(
                        held.cls, left, edge=held.cls == 1 and _edge_exit(m, held.ident)):
                    self.targets_done.remove(done)   # nothing as good is left: given again from now (WP7.22)
            f = _Finder(self, m, x, y, ways)
        for c in (1, 2, 3, "small", 6, 4, 5):
            p = f.side(small=True) if c == "small" else f.best(c)
            if p is not None:
                return self._hold(key, p)
        if f.far_left:          # only places too far away have something left: said of this place only (WP7.89)
            return f.nothing_here().target(key)
        return None

    def _hold(self, key: str, p: "_Pick") -> "Target":
        """Give ``p`` from now on (until ``_Finder.keep`` ends it)."""
        self.held[key] = _Held(p.cls, p.ident, p.tile, self.acts, last=self.acts, near=p.steps, front=p.front,
                               walk=p.steps)
        return p.target(key)

    def place_of(self, key: str, text: str) -> str | None:
        """The location label of the place a text points at (module docstring, "A goal's place"):
        the places the player has been where a coordinate in ``text`` ("(5,14)" or "5,14") is the
        tile of something the memory holds there (a door, stairs, exit mat, sign, person or thing);
        the current place ``key`` when it is one of them, else the one place, else None.

        Since WP7.42, before that: a place the text names by its label (``_named_in``; of several, the
        one that holds one of the coordinates, else the first named); and after the current place's
        own tiles, the current place when every coordinate lies inside it and no other place holds as
        many as half of them. In the Qwen3.8 Flash game of Dec 3, 2026 "In Route 4, ... cannot move up
        from (21,10) to (21,9), ..." (seven coordinates, written on Route 4) was stamped "Pewter City -
        Museum 1F", where (21,9) is a person.

        Since Dec 6, 2026: a named place that holds none of the coordinates gives way to the current
        place when the current place holds one: "Navigate to the ladder at (5,10) to reach the exit to
        Route 4", written in Mt. Moon - B2F where (5,10) is the ladder, was stamped "Route 4".

        Since WP7.76: with two coordinates or more all inside the current place, the current place wins unless
        another place holds more than half of them (before: half or more). Luna's goal "press the switch at
        (20,16) with the boulder from (7,18)", written in Victory Road - 1F, went to Viridian City, whose sign
        is at (20,16); one coordinate alone still goes to the place that holds it.

        First of all, since Dec 13, 2026 (item 109): the place named right after a coordinate (``tied_place``).

        Since Dec 14, 2026 (item 122): when none of several named places holds a coordinate, the one named last before
        the first coordinate and large enough for it, not the first named (``_named_before``); and a bare floor number
        ("2F") is the floor of the current place's building (item 131, ``floor_named``)."""
        coords = coords_in(text)
        if not coords:
            return None
        tied = tied_place(text, self.maps.values())
        if tied is not None and any(tied.inside(*c) for c in coords):
            return tied.name
        floor = floor_named(text, self.maps.values(), self.maps[key].name if key in self.maps else None)
        if floor is not None:
            return floor.name
        hits = [o for o in sorted(self.maps.values(), key=lambda o: o.key)
                if any(_holds(o, c) for c in coords)]
        named = _named_in(text, self.maps.values())
        holding = [o for o in named if o.key in {h.key for h in hits}]
        if holding:
            return (holding[0] if len(holding) == 1 else named[0]).name
        if any(o.key == key for o in hits):
            return self.maps[key].name
        if named:
            return (_named_before(text, named) or named[0]).name
        here = self.maps.get(key)
        if here is not None and hits and all(here.inside(*c) for c in coords) and len(coords) > 1 \
                and max(sum(_holds(o, c) for c in coords) for o in hits) * 2 <= len(coords):
            return here.name
        return hits[0].name if len(hits) == 1 else None

    # --- what the memory says of a tile or an exit (the executor's notes, WP7.12) -------------

    def dark_seen(self, key: str, dark: bool) -> frozenset | None:
        """The tiles of map ``key`` seen so far when the place is ``dark`` now (``tilemap.flash_level``), for
        the walks to keep to (``pathfind.GridTerrain.seen``, WP7.62); None when it is lit (walks go anywhere)."""
        if not dark:
            return None
        m = self.maps.get(key)
        return frozenset(m.seen) if m is not None else frozenset()

    def exit_at(self, key: str, tile: tuple[int, int]) -> Exit | None:
        """The exit remembered at ``tile`` of map ``key``, or None."""
        m = self.maps.get(key)
        return m.exits.get(tuple(tile)) if m is not None else None

    def person_since(self, text: str, acts_ago: int, quote: bool = True) -> str | None:
        """What the memory last heard from a person ``text`` names, when it was heard within the last
        ``acts_ago`` acts (after ``text`` was written; WP7.74), as one sentence: 'The little girl "LOSTELLE" at
        (3,4) in Three Island - House 1 was talked to 45 turns ago, after this was written, and said "Hi, RED!
        You're always so cool!"'. A person is named by a label the game printed for them (``Person.known_as``)
        or the name a battle gave them (``Person.name``), matched as whole words, ignoring case and accents.
        The latest such conversation wins; None when there is none, or none since. Read-only."""
        flat = _folded(text)
        best: tuple[int, MapMemory, Person, str] | None = None
        for m in self.maps.values():
            for p in m.people.values():
                if p.category != "person" or p.last_act is None or self.acts - p.last_act >= acts_ago:
                    continue
                for name in (p.known_as, p.name):
                    if not name or len(name) < 3 or name.upper() == "RED":
                        continue
                    if re.search(rf"(?<![\w]){re.escape(_folded(name))}(?![\w])", flat) and \
                            (best is None or p.last_act > best[0]):
                        best = (p.last_act, m, p, name)
        if best is None:
            return None
        act, m, p, name = best
        ago = self.acts - act + 1          # the last act was the turn before this prompt: "1 turn ago"
        when = f"{ago} turn{'s' if ago != 1 else ''} ago"
        who = f'{p.word} "{name}"' if not p.name else p.who
        said = f', and said "{p.quote}"' if p.quote and quote else ""
        return f"The {who} at ({p.x},{p.y}) in {m.name} was talked to {when}, after this was written{said}."

    def where_else(self, key: str, tile: tuple[int, int], limit: int = MAX_ELSEWHERE,
                   named: str | None = None) -> str | None:
        """What the memory holds at exactly ``tile`` in places other than map ``key``, as one
        sentence ("In Pallet Town, (16,13) is a door that leads here."), latest visited first, at
        most ``limit`` places (``MAX_ELSEWHERE``); None when it holds nothing there. For a ``walk_to``
        to a tile outside the current place (WP7.12): the model took the coordinate from another one;
        and for a goal's coordinates (``spots.py``, WP7.26). Since WP7.71 only places whose thing there leads
        here, or that ``named`` names (``elsewhere_list``)."""
        found = self.elsewhere_list(key, tile, limit, named)
        if not found:
            return None
        text = "; ".join(found)
        return text[0].upper() + text[1:] + "."

    def holds_named(self, key: str, tile: tuple[int, int]) -> bool:
        """The memory holds something named at ``tile`` of map ``key``: an exit, a sign, someone or
        something seen there (not gone), or a tile looked at (WP7.47)."""
        o = self.maps.get(key)
        if o is None:
            return False
        t = tuple(tile)
        return (t in o.exits or t in o.signs or t in o.sign_tiles or t in o.looks
                or any(not p.gone and (p.x, p.y) == t for p in o.people.values()))

    def led_here(self, key: str, tile: tuple[int, int]) -> str | None:
        """For a walk_to with no way on map ``key``: "In Victory Road - 1F, (3,2) is stairs or an entrance that leads
        here.", when ``tile`` is a way on the place the player came from at the last map change and it leads to
        ``key`` (WP7.82); else None."""
        if not self.crossings or self.crossings[-1][1] != key:
            return None
        left = self.maps.get(self.crossings[-1][0])
        e = left.exits.get(tuple(tile)) if left is not None and left.key != key else None
        if e is None or not (e.leads_key == key if e.used else e.came_key == key):
            return None
        return next((f"{c[0].upper()}{c[1:]}." for c in self.elsewhere_list(key, tile, len(self.maps))
                     if c.startswith(f"in {_shortener(self.maps[key].name)(left.name)}, ")), None)

    def elsewhere_list(self, key: str, tile: tuple[int, int], limit: int = MAX_ELSEWHERE,
                       named: str | None = None) -> list[str]:
        """``where_else``'s clauses, one per place ("in Pallet Town, (16,13) is a door that leads here"),
        latest visited first, at most ``limit``. Only a place whose thing at ``tile`` is a way that leads into map
        ``key``, or a place ``named`` names (the text the coordinates came from: a place it names, or a place of a town
        it names, "Viridian City - Pokémon Center 1F" for "Viridian City"), is named (WP7.71): before, a walk_to (20,9) on Silph Co. 3F was answered "In Lavender Town, (20,9) is
        where you last saw the little girl." (Luna T16738), and (5,13) on Route 9 named Route 2's exit mat."""
        here = self.maps.get(key)
        short = _shortener(here.name if here is not None else "")
        hit = [o.name for o in _named_in(named, self.maps.values())] if named else []
        allowed = {o.key for o in self.maps.values() if any(o.name == n or o.name.startswith(n + " - ") for n in hit)}
        x, y = tile
        found = []
        for o in sorted(self.maps.values(), key=lambda o: (-o.visit, o.key)):
            if o.key == key:
                continue
            what = None
            e = o.exits.get((x, y))
            if e is not None:
                what = {K_DOOR: "a door", K_ENTRANCE: "stairs or an entrance", K_MAT: "an exit mat",
                        K_STAIRS: "stairs"}.get(e.kind) or f"on the {SIDE_WORDS[e.direction or 'up']} edge"
                that = ", which" if e.kind == K_EDGE else " that"
                dest_key, dest = (e.leads_key, e.leads_to) if e.used and e.leads_to else (e.came_key, e.came_from)
                if dest_key == key or (dest_key is None and here is not None and dest == here.name):
                    what += f"{that} leads here"
                    found.append(f"in {short(o.name)}, ({x},{y}) is {what}")
                    if len(found) == limit:
                        break
                    continue
                if o.key not in allowed:
                    continue
                if dest:
                    dest = _parts.dest_name(self, o.key, [(x, y)], e.kind, e.direction, dest_key, dest)
                    what += f"{that} leads to {short(dest)}"
            elif o.key not in allowed:
                continue
            elif (x, y) in o.signs or (x, y) in o.sign_tiles:
                what = "a sign"
            else:
                p = next((p for p in o.people.values() if not p.gone and (p.x, p.y) == (x, y)), None)
                if p is not None:
                    what = p.the if p.category == "thing" else f"where you last saw {p.the}"
            if what is not None:
                found.append(f"in {short(o.name)}, ({x},{y}) is {what}")
            if len(found) == limit:
                break
        return found

    # --- saving --------------------------------------------------------------------

    def to_json(self) -> dict[str, Any]:
        return {
            "version": MEMORY_VERSION,
            "visits": self.visits,
            **({"acts": self.acts} if self.acts else {}),
            "maps": {k: m.to_json() for k, m in sorted(self.maps.items())},
            **({"stays": self._visits_json()} if self.stays or self._visit is not None else {}),
            **({"targets": self._targets_json()} if self.held or self.targets_done else {}),
            **({"live_blocks": live} if (live := self._live_json()) else {}),
            **({"scene_reset": reset} if (reset := self._reset_json()) else {}),
            **({"arrival_blocks": base} if (base := self._arrival_json()) else {}),
            **({"leaves": leaves} if (leaves := self.leaves.to_json()) else {}),
            **({"regions": regions} if (regions := self._regions_json()) else {}),
            **({"retired": retired} if (retired := self._retired_json()) else {}),
            **({"ledger": ledger} if (ledger := self.ledger.to_json(self.maps)) else {}),
        }

    def _regions_json(self) -> dict[str, list[list[Any]]]:
        """``regions`` (WP7.71): an entry that is a part of the map now as ``[act, x, y]`` (its first tile; read back
        as the part there, ``_regions_of``), any other as ``[act, packed tiles]``."""
        out: dict[str, list[list[Any]]] = {}
        for key, regions in sorted(self.regions.items()):
            m = self.maps.get(key)
            if m is None or not regions:
                continue
            raw = self.parts.raw(key) if self.parts is not None and hasattr(self.parts, "raw") else None
            now = [p.tiles for p in raw.parts] if raw is not None else []
            rows = []
            for tiles, act in regions:
                if not isinstance(tiles, frozenset):
                    rows.append([act, tiles[0], tiles[1]])
                elif any(t is tiles for t in now) or tiles in now:
                    x, y = min(tiles, key=lambda t: (t[1], t[0]))
                    rows.append([act, x, y])
                else:
                    rows.append([act, _pack(set(tiles), m.width, m.height)])
            out[key] = rows
        return out

    def _retired_json(self) -> list[list[Any]]:
        out = []
        for name, (key, tiles, act) in sorted(self.retired.items()):
            m = self.maps.get(key)
            if m is not None:
                out.append([name, key, act, _pack(set(tiles), m.width, m.height)])
        return out

    def _merge_regions(self, data: dict[str, Any] | None, retired: list[Any] | None) -> None:
        """Take saved ``regions`` and ``retired`` back (WP7.71; absent before): a map's saved regions when its
        newest is newer than this memory's, a saved retired name when this memory has none newer."""
        for key, rows in (data or {}).items():
            m = self.maps.get(str(key))
            if m is None:
                continue
            saved = []
            for row in rows:
                if len(row) == 3:
                    saved.append([(int(row[1]), int(row[2])), int(row[0])])
                else:
                    saved.append([frozenset(_unpack(row[1], m.width, m.height)), int(row[0])])
            mine = self.regions.get(str(key))
            if not mine or max(r[1] for r in saved) > max(r[1] for r in mine):
                self.regions[str(key)] = saved
        for name, key, act, packed in retired or ():
            m = self.maps.get(str(key))
            if m is None or (name in self.retired and self.retired[name][2] >= int(act)):
                continue
            self.retired[str(name)] = (str(key), frozenset(_unpack(packed, m.width, m.height)), int(act))

    def _reset_json(self) -> dict[str, Any]:
        """The maps whose scene values the game set back to 0 since last seen (``parts.ObjectState.reset``, WP7.76)."""
        objects = getattr(self.parts, "objects", None)
        return objects.reset_json() if objects is not None and hasattr(objects, "reset_json") else {}

    def _arrival_json(self) -> dict[str, Any]:
        """The blocks at the scene's start of the maps changed since (``parts.ObjectState.arrival``, WP7.77)."""
        objects = getattr(self.parts, "objects", None)
        return objects.arrival_json() if objects is not None and hasattr(objects, "arrival_json") else {}

    def _live_json(self) -> dict[str, Any]:
        """The blocks of the maps a script changed when last seen (``parts.ObjectState.remembered``, WP7.64)."""
        objects = getattr(self.parts, "objects", None)
        return objects.remembered_json() if objects is not None and hasattr(objects, "remembered_json") else {}

    def _visits_json(self) -> dict[str, Any]:
        return {
            "places": {k: [s.name, s.count, s.last.to_json() if s.last is not None else None]
                       for k, s in sorted(self.stays.items())},
            "crossings": [list(c) for c in self.crossings],
            "current": self._visit.to_json() if self._visit is not None else None,
        }

    def _merge_visits(self, data: dict[str, Any] | None) -> None:
        """Add saved visits to these (WP7.15): the higher count and the later last visit of each
        place, the map changes of both, and the saved visit going on, since the game is now where
        the saved memory was. No visit is counted and no map change is added by loading. A memory
        saved before WP7.15 has none: the visit going on is then begun at the next reading, counted
        only for a place never counted."""
        if not data:
            return
        for key, (name, count, last) in data.get("places", {}).items():
            stay = self.stays.setdefault(key, Stay(place_label(str(name))))
            stay.count = max(stay.count, int(count))
            saved = Visit.from_json(last) if last else None
            if saved is not None and (stay.last is None or (saved.ended or 0) > (stay.last.ended or 0)):
                stay.last = saved
        saved_crossings = [(str(a), str(b), int(t)) for a, b, t in data.get("crossings", ())]
        merged = [c for c in saved_crossings if c not in self.crossings] + self.crossings
        self.crossings = sorted(merged, key=lambda c: c[2])[-MAX_CROSSINGS:]     # stable: same-act order kept
        current = data.get("current")
        self._visit = Visit.from_json(current) if current else None

    def merge_json(self, data: dict[str, Any] | None) -> None:
        """Add a saved memory to this one (a union: what was seen stays seen)."""
        if not data:
            return
        if data.get("version") != MEMORY_VERSION:
            raise ValueError(f"exploration memory version {data.get('version')!r} is not {MEMORY_VERSION}")
        for key, raw in data["maps"].items():
            saved = MapMemory.from_json(key, raw)
            m = self.maps.get(key)
            if m is None:
                self.maps[key] = saved
                saved.sealed = partial(self._sealed, key)
                continue
            m.seen |= saved.seen
            m.stood |= saved.stood
            m.edges |= saved.edges
            for t, e in saved.exits.items():
                mine = m.exits.get(t)
                if mine is None:
                    m.exits[t] = e
                else:
                    mine.used = mine.used or e.used
                    mine.leads_to = mine.leads_to or e.leads_to
                    mine.came_from = mine.came_from or e.came_from
                    mine.leads_key = mine.leads_key or e.leads_key
                    mine.came_key = mine.came_key or e.came_key
                    mine.arrived_from = mine.arrived_from or e.arrived_from
                    mine.arrived_key = mine.arrived_key or e.arrived_key
                    mine.tried = mine.tried or e.tried
                    if e.uses > mine.uses:        # the saved count is ahead (a fresh adapter)
                        mine.uses, mine.passes = e.uses, list(e.passes)
            for lid, p in saved.people.items():
                mine = m.people.get(lid)
                if mine is None:
                    m.people[lid] = p
                else:
                    mine.talked = mine.talked or p.talked
                    mine.beaten = mine.beaten or p.beaten
                    mine.trainer = mine.trainer or p.trainer
                    mine.name = mine.name or p.name
                    if p.talks > mine.talks:
                        mine.talks, mine.same, mine.said = p.talks, p.same, p.said
                        mine.quote, mine.speaker = p.quote, p.speaker
                        mine.last_act = p.last_act if p.last_act is not None else mine.last_act
                    elif mine.quote is None and p.quote is not None:
                        mine.quote, mine.speaker = p.quote, p.speaker
                    mine.known_as = mine.known_as or p.known_as
            for t, text in saved.signs.items():
                m.signs.setdefault(t, text)
            for t, r in saved.sign_reads.items():
                if t not in m.sign_reads or r.reads > m.sign_reads[t].reads:   # the saved count is ahead
                    m.sign_reads[t] = r
            for t, r in saved.looks.items():
                if t not in m.looks or r.reads > m.looks[t].reads:     # the saved count is ahead
                    m.looks[t] = r
            for t, k in saved.sign_tiles.items():
                m.sign_tiles.setdefault(t, k)
            if saved.reach_visit > m.reach_visit or not m.reach:      # the newer visit's readings (WP7.42)
                m.reach, m.reach_visit = set(saved.reach), saved.reach_visit
                m.reach_earlier = set(saved.reach_earlier)
            elif saved.reach_visit == m.reach_visit:
                m.reach |= saved.reach
                m.reach_earlier |= saved.reach_earlier
            m.rim |= saved.rim
            m.closed |= saved.closed
            for k, (a, n) in saved.walk_answers.items():
                if k not in m.walk_answers or n > m.walk_answers[k][1]:   # the saved count is ahead
                    m.walk_answers[k] = (a, n)
            for lid, act in saved.cleared.items():
                m.cleared[lid] = max(act, m.cleared.get(lid, act))
            for t, s in saved.switches.items():
                if t not in m.switches or s.act > m.switches[t].act:
                    m.switches[t] = s
            for t, act in saved.stops.items():
                m.stops[t] = max(act, m.stops.get(t, act))
                info = saved.stop_info.get(t)
                if info is not None and (t not in m.stop_info or info.times > m.stop_info[t].times):
                    m.stop_info[t] = info
                if t in saved.stop_watch and t not in m.stop_watch:
                    m.stop_watch[t] = saved.stop_watch[t]
            m.visit = max(m.visit, saved.visit)
        self._sort_arrivals()                                      # WP7.78
        self.visits = max(self.visits, int(data["visits"]))
        self.acts = max(self.acts, int(data.get("acts", 0)))      # absent before WP7.12
        self._merge_visits(data.get("stays"))                      # absent before WP7.15
        self._merge_targets(data.get("targets"))                   # absent before WP7.17
        objects = getattr(self.parts, "objects", None)
        if objects is not None and hasattr(objects, "load_remembered"):
            objects.load_remembered(data.get("live_blocks"))       # absent before WP7.64
        if objects is not None and hasattr(objects, "load_arrival"):
            objects.load_arrival(data.get("arrival_blocks"))       # absent before WP7.77
        self.leaves.merge_json(data.get("leaves"))                 # absent before WP7.77
        if objects is not None and hasattr(objects, "load_reset"):
            objects.load_reset(data.get("scene_reset"))            # absent before WP7.76
        self._merge_regions(data.get("regions"), data.get("retired"))     # absent before WP7.71
        self.ledger.load(data.get("ledger"), self.maps)                   # absent before WP7.81
        # A memory saved before WP7.18 kept a stop whose message carried the player away: its act
        # ended with a change of map through no exit of the place (the exits' passes say which).
        for source, _, act in self.crossings:
            m = self.maps.get(source)
            if m is not None and act in m.stops.values() and not any(act in e.passes for e in m.exits.values()):
                _forget_carried(m, act, self.shut_stops.get(m.key, ()))

    def _targets_json(self) -> dict[str, Any]:
        return {
            "held": {k: h.to_json() for k, h in sorted(self.held.items())},
            "done": [[k, c, list(i) if isinstance(i, tuple) else i, a] for k, c, i, a in self.targets_done],
        }

    def _merge_targets(self, data: dict[str, Any] | None) -> None:
        """The saved targets given (the game is now where the saved memory was, so they replace
        those of the same map) and the saved ended ones, added to these."""
        if not data:
            return
        for k, raw in data.get("held", {}).items():
            self.held[str(k)] = _Held.from_json(raw)
        for k, c, i, a in data.get("done", ()):
            entry = (str(k), int(c), tuple(i) if isinstance(i, list) else i, int(a))
            if entry not in self.targets_done:
                self.targets_done.append(entry)


@dataclass(frozen=True)
class Target:
    """The exploration target (``Explorer.target``)."""
    text: str
    """The line, one of (WP7.17; directions on all since WP7.23): ``A way out of here you have not
    used: the north edge at x=12..13, 4 steps from here to (12,0) (north of you), then UP crosses
    it.``; ``The north side of this place has not been seen: (10,4), 8 steps from here (north of you),
    brings more of it into view.``; ``Ground you have not walked: (10,10), 6 steps from here (east of
    you).``; ``Nothing left here. In Pallet Town (through the exit mat at (6,12), 3 steps from here
    (south of you), then press DOWN): the north side has not been seen.``; ``Left here: the floor switch at (20,16) is
    not pressed; (12,14..15) are blocked now and were open until 87 turns ago.`` (WP7.79)"""
    key: str
    """The map (``G.N``) the tile is on: always the current one since WP7.17."""
    tile: tuple[int, int]
    """The tile to walk to (for an exit, the one it is used from)."""
    steps: int | None
    """The walk's length, counted as the feedback counts a walk (WP7.11)."""
    kind: str = "ground"
    """``exit``, ``side``, ``ground`` or ``elsewhere`` (classes 1 to 4); ``side`` also for class 5, the
    part left of a side whose edge line was mostly on screen (WP7.31); ``left_here`` for class 6 (WP7.79);
    ``opened`` only from the ledger of the visit (``localledger.py``, WP7.81)."""
    press: str | None = None
    """For ``exit``, ``elsewhere`` and ``opened``: the direction to press from ``tile`` (``up``...) to go through."""


STOP_ACTS = 30
"""Acts for which the exploration target avoids a tile where a step started a message by itself
(``MapMemory.stops``): long enough not to send the player back into it again and again, short
enough that a script the story has since switched off (Oak stopping the player at the edge of
Pallet Town) does not close the way for good."""
MAX_SHUT_MEMO = 64
"""Results of ``Explorer._read_shut`` kept (one per map, its stops and the objects standing)."""
FIRM_STOP_TIMES = 2
"""A stop met this many times in a row with the same message does not lapse after ``STOP_ACTS`` (WP7.19):
it holds until the player stands free on its tile or the story moves on (``Explorer.update``'s
``story``). In the 23:13 Gemma run of Nov 29, 2026 the old man's "I absolutely forbid you from going
through here!" at (22,11) of Viridian City stopped the walks of turns 368, 418 and 424; 30 acts after
the last one the north came back as the target (turns 470 and 482 to 494)."""
TARGET_ACTS = 25
"""A target is given in at most this many acts (WP7.17); then it is ended as not reached. Since WP7.18
only the acts it was given in count: acts spent in another place or in a battle do not. In the Nov 29
22:13 Gemma run Pallet Town's north edge, given in 5 acts before Oak's scene, timed out on the first
turn back from the lab 21 acts later and was kept out for 30 more. Since WP7.22 one that times out is
set aside only when something as good is left (``_Finder.as_good``); else it is given again."""
DONE_ACTS = 30
"""A target ended without being reached (no way to it any more, ``TARGET_ACTS``, or walked away from)
is not offered again for this many acts (WP7.17). Not for one that only a recent stop closes (the stop
keeps it out while it lasts), and not for a side whose ground the player has been seeing meanwhile."""
AWAY_ACTS = 3
AWAY_STEPS = 8
"""A side or ground target whose walk has grown in ``AWAY_ACTS`` acts in a row it was given in, to this
many steps or more past the shortest it had on this visit, is ended: the player is walking away from
it (WP7.18; the 22:13 run named the south of Route 1, behind the player, for 18 turns while the walk
grew from 17 to 35 steps). One long jump is not enough: going into a house and coming out of another
door changes the walk at once without saying anything about the target."""
NEARER_STEPS = 8
"""A held side target gives way to a tile of the same side picked from where the player is now
(``_Finder.side(of=...)``) whose walk is at most half as long as the walk to the held tile, and at
least this many steps shorter (WP7.36), while the walk to the held tile has not grown since the last
act it was given in (a player walking away from it is the business of ``AWAY_ACTS``, which may set the
side aside for another). In the Gemma 4 12B run of Dec 2, 2026 a side of Mt. Moon 1F picked 67 steps
off was still named at 52 to 59 steps on turns 750 to 752, while the same side picked from the
player's tile was 3 to 7 steps away; small differences do not count, so the line does not change with
every step."""
KIND_EXITS = 2
"""For a class-4 target, what each kind down from a way out not used (a side not seen, then ground not
walked) costs a place, in exits away (``_place_rank``, WP7.38): a place with a side not seen comes
before one with a way out not used when it is at least ``KIND_EXITS`` exits nearer, ground before a
way out at ``2 * KIND_EXITS`` (a tie goes to the nearer place since Dec 5, 2026; one more each before). In the Gemma 4 12B run of Dec 3, 2026 an unused door of Pewter City,
4 and 5 exits away, was named from Mt. Moon B1F and B2F on 332 prompts of turns 1751 to 2400, while
1F, 1 and 2 exits away, still had sides not seen, and through them a part of B1F not seen before. With
1 or 2 every target test and replay gives the same lines; 2 keeps closer to the kind first (WP7.24),
3 would have kept Pewter City from B1F (4 against 1 + 3)."""
TARGET_MIN_STEPS = 3
"""A side to see or ground to walk is named only this many steps away or more (WP7.17): 43 of 159
lines of the 19:27 Gemma run named a tile 1 or 2 steps away, which the model does on its own. Since
WP7.18 a side whose only such tiles are 2 steps away (and 2 tiles across or down) is still named with
one of them rather than passed over: a walker on Route 1 two steps below the last rows of the north
side was sent west and then 18 steps back south-east before the north edge came into view. Since
WP7.22 a side may be named from a nearer tile (1 step or more) whose screen shows tiles past the map's
edge not seen yet (``_Finder.side``)."""
WALKED_NEAR = 2
"""Ground within this many tiles (across and down, either) of a tile stood on counts as walked
(WP7.17): the same 5 x 5 as the old blocks, but centred on the player's tiles. The old blocks were
aligned to multiples of 5, so standing at (3,3) left (5,3), two tiles away, in a block never walked,
and the line named it for 74 turns."""
MIN_PATCH = 12
"""Ground not walked is named only in a patch of at least this many such tiles side by side."""
DONE_RADIUS = 4
"""Ground not walked within this many tiles of a ground target ended unreached is not offered."""
MIN_GAIN = 6
"""A side to see is named only from a tile that brings at least this many tiles of it on screen, or all
of it when fewer are left (WP7.56, ``_Window.least``)."""
_CLASSES = (1, 2, 3, 6, 4, 5)
"""The target's classes in the order they are given (``_Finder``). 6, what is left in this place besides ways out,
sides and ground (``lefthere.LeftHere``, WP7.79), comes before another place."""
SCREEN_LEFT, SCREEN_RIGHT, SCREEN_UP, SCREEN_DOWN = 7, 7, 5, 5
"""The window ``tilemap`` reads around the player (its ``VIEW_*``: 15 x 11) and ``_see`` marks."""


@dataclass
class _Held:
    """A target given: its class, what it is (1: the exit group's first tile; 2 and 5: the side; 3: the
    tile; 4: the other place's key), the tile named and the act it was first given in; since WP7.18
    also the acts it was given in (``shown``, the last one ``last``), the shortest walk to it given
    on this visit (``near``), the walk the last act it was given in (``walk``) and in how many of
    those acts in a row the walk had grown (``grew``), and, for a side, the furthest row or column seen
    toward it when it was first given (``front``, ``_front``)."""
    cls: int
    ident: Any
    tile: tuple[int, int]
    given: int
    shown: int = 1
    last: int = -1
    near: int | None = None
    front: int | None = None
    walk: int | None = None
    grew: int = 0

    def count(self, act: int, steps: int | None) -> None:
        """Given again in ``act`` with a walk of ``steps``."""
        if act != self.last:
            self.shown += 1
            self.last = act
            self.grew = self.grew + 1 if steps is not None and self.walk is not None and steps > self.walk else 0
            self.walk = steps
        if steps is not None:
            self.near = steps if self.near is None else min(self.near, steps)

    def new_visit(self) -> None:
        """The player left the place and came back since it was last given: walking away from it is
        judged from here."""
        self.near, self.walk, self.grew = None, None, 0

    def away(self, act: int, steps: int) -> bool:
        """A walk of ``steps`` in ``act`` would be the ``AWAY_ACTS``-th act in a row it was given in
        with a longer walk, and ``AWAY_STEPS`` or more longer than the shortest of this visit."""
        return act != self.last and self.walk is not None and steps > self.walk and self.grew + 1 >= AWAY_ACTS \
            and self.near is not None and steps >= self.near + AWAY_STEPS

    def to_json(self) -> list[Any]:
        return [self.cls, list(self.ident) if isinstance(self.ident, tuple) else self.ident,
                list(self.tile), self.given, self.shown, self.last, self.near, self.front, self.walk, self.grew]

    @classmethod
    def from_json(cls, data: list[Any]) -> "_Held":
        c, ident, tile, given, *rest = data            # four items before WP7.18
        shown, last, near, front, walk, grew = (list(rest) + [1, int(given), None, None, None, 0][len(rest):])[:6]

        def opt(v):
            return None if v is None else int(v)
        return cls(int(c), tuple(ident) if isinstance(ident, list) else ident, (int(tile[0]), int(tile[1])),
                   int(given), int(shown), int(last), opt(near), opt(front), opt(walk), int(grew))


@dataclass
class _Pick:
    """A candidate target of one class (``_Finder``)."""
    cls: int
    ident: Any
    tile: tuple[int, int]
    steps: int
    text: str
    press: str | None = None
    front: int | None = None
    """For a side: the furthest row or column seen toward it (``_front``)."""
    way_out: bool = False
    """For another place (class 4): what it has left is a way out not used (WP7.19)."""
    left: int | None = None
    """For another place (class 4): the kind of what it has left, 1 to 3 as the classes (WP7.22)."""

    def target(self, key: str) -> Target:
        kind = {1: "exit", 2: "side", 3: "ground", 4: "elsewhere", 5: "side", 6: "left_here", 7: "nothing"}[self.cls]
        return Target(self.text, key, self.tile, self.steps, kind, self.press)


def _place_rank(kind: int, hops: int) -> tuple[int, int, int]:
    """How another place ranks for a class-4 target (``_Finder.elsewhere``, ``left_rank``; smaller is
    better), from the kind of what it has left (``_Finder._left_in``: 1 a way out not used, 2 a side
    not seen, 3 ground not walked) and the exits from here to it: the exits, with ``KIND_EXITS`` more
    for each kind down from a way out; then the exits, then the kind (WP7.38; the kind first, then the
    exits, until then). On a tie the nearer place wins (the user's decision of Dec 5, 2026): in the
    Qwen 4 game of Dec 5, from Mt. Moon B1F, B2F's middle part (1 exit, a side not seen: 3) tied with
    the Route 4 Pokémon Center's stairs to 2F (3 exits, a way out: 3), and the kind gave it to the
    stairs, a link room, over the one part that led on."""
    return hops + KIND_EXITS * (kind - 1), hops, kind


def _forget_carried(m: MapMemory, act: int, shut=()) -> None:
    """The message a step onto a stop of ``m`` started in ``act`` ended with the game taking the player
    to another place (no direction pressed, a text box up at the last reading there): the scene that
    stop started has played, and the stop closes nothing any more (WP7.18). Met in the Nov 29 22:13
    Gemma run: Oak's "Hey! Wait!" at (13,1) of Pallet Town led the player into the lab, and the stop
    kept the town's north edge out of the target for the first 9 turns back after the starter. Not one of ``shut``
    (WP7.83): Vermilion's sailor, whose ferry took the player to the islands, lets nobody past him the next time."""
    for t in [t for t, a in m.stops.items() if a == act and t not in shut]:
        _drop_stop(m, t)


def _drop_stop(m: MapMemory, t: tuple[int, int]) -> None:
    m.stops.pop(t, None)
    m.stop_info.pop(t, None)
    m.stop_watch.pop(t, None)


def _front(m: MapMemory, side: str) -> int:
    """The furthest row (north, south) or column (west, east) of ``m`` seen toward ``side``, counting
    the rim: it moves only when the player has seen further that way (WP7.18). A count of the side's
    tiles not seen would not do: seeing new columns to the east adds tiles to the north side."""
    tiles = m.seen | m.rim
    if side == "up":
        return min(y for _, y in tiles)
    if side == "down":
        return max(y for _, y in tiles)
    if side == "left":
        return min(x for x, _ in tiles)
    return max(x for x, _ in tiles)


def _past(at: tuple[int, int], tile: tuple[int, int], side: str) -> bool:
    """The player at ``at`` is further toward ``side`` than ``tile`` (WP7.23)."""
    return {"up": at[1] < tile[1], "down": at[1] > tile[1],
            "left": at[0] < tile[0], "right": at[0] > tile[0]}[side]


def _cheb(a: tuple[int, int], b: tuple[int, int]) -> int:
    return max(abs(a[0] - b[0]), abs(a[1] - b[1]))


def _rim_from_edges(m: MapMemory) -> set[tuple[int, int]]:
    """For a memory saved before WP7.17: the tiles past each seen edge tile, on the sides some
    window passed (``edges``)."""
    out = set()
    for x, y in m.seen:
        if y == 0 and "up" in m.edges:
            out.add((x, -1))
        if y == m.height - 1 and "down" in m.edges:
            out.add((x, m.height))
        if x == 0 and "left" in m.edges:
            out.add((-1, y))
        if x == m.width - 1 and "right" in m.edges:
            out.add((m.width, y))
    return out


def _view(m: MapMemory) -> tuple[int, int, int, int]:
    """How far the screen shows from the player in ``m`` (left, right, up, down): the whole screen, or while
    the place is dark only the lit tiles (``MapMemory.dark``, WP7.62)."""
    if m.dark:
        return m.dark, m.dark, m.dark, m.dark
    return SCREEN_LEFT, SCREEN_RIGHT, SCREEN_UP, SCREEN_DOWN


def _past_side(m: MapMemory, x: int, y: int) -> bool:
    """(x, y) is a rim tile of ``m``: one step past an edge, beside a tile of the map."""
    return (0 <= x < m.width and y in (-1, m.height)) or (0 <= y < m.height and x in (-1, m.width))


def _sides_shown(m: MapMemory, x: int, y: int) -> list[str]:
    """The sides whose end a tile on screen at (x, y) shows, by ``_see``'s rule: a tile past the edge, or on
    the last row or column where no map connects (``closed``)."""
    out = []
    for side, past, last in (("left", x < 0, x <= 0), ("up", y < 0, y <= 0),
                             ("right", x >= m.width, x >= m.width - 1), ("down", y >= m.height, y >= m.height - 1)):
        if past or (side in m.closed and last):
            out.append(side)
    return out


def _relight(m: MapMemory, offsets: set[tuple[int, int]]) -> None:
    """A memory of a dark place saved before WP7.62 had every reading's whole screen marked seen, although only
    the light around the player was on screen (the Codex Sol game in Rock Tunnel, Dec 8, 2026: "Explored so
    far" showed all of it). Cut it back to what ``offsets`` (the lit tiles around the player) showed from every
    tile stood on: ``seen``, ``rim`` and ``edges``, and the exits, signs and people seen only in the dark
    (never used, tried, read, talked to or battled)."""
    lit = {(sx + dx, sy + dy) for sx, sy in m.stood for dx, dy in offsets}
    m.seen = {t for t in m.seen if t in lit} | set(m.stood)
    m.rim = {t for t in m.rim if t in lit}
    m.edges = {s for t in lit for s in _sides_shown(m, *t)} & m.edges
    m.exits = {t: e for t, e in m.exits.items()
               if t in m.seen or e.used or e.tried or e.came_from or e.uses}
    m.sign_tiles = {t: k for t, k in m.sign_tiles.items() if t in m.seen or t in m.signs}
    m.people = {lid: p for lid, p in m.people.items()
                if (p.x, p.y) in m.seen or p.talked or p.talks or p.beaten or p.name}


def _stopped_sides(m: MapMemory, sw: "_StopWays", sides) -> dict[str, tuple[int, int]]:
    """Of ``sides`` (each brought into view by some walk from here), those that only a walk past a stop in force
    brings into view, each with that stop (WP7.76): the walks with the stops closed (``_StopWays.free``, less the
    tiles found past a stop at earlier readings) show none of their ends, and the tiles past the stop do. Exits and
    people past a stop said so since WP7.19; the "Not seen yet" line and the untried sides did not, and in Viridian
    City "how far this place goes to the north" stood with nothing to say that the old man's stop closed it."""
    if not sw.stops:
        return {}
    past = set().union(*sw.past.values()) if sw.past else set()
    free = {t for t in sw.free.tiles if t not in past}
    open_ = _sides_in_view(m, free)
    out: dict[str, tuple[int, int]] = {}
    for side in sides:
        if side in open_:
            continue
        stop = next((t for t in sw.stops if side in _sides_in_view(m, sw.behind(t) | sw.past.get(t, set()))), None)
        if stop is not None:
            out[side] = stop
    return out


def _sides_in_view(m: MapMemory, reach) -> set[str]:
    """The sides of ``m`` whose end the screen shows from some tile of ``reach`` (the planner's walks
    from where the player stands): past the edge (``_see`` adds the side to ``edges`` then), or its last
    row or column where no map connects (``closed``). A side not in it is one no walk from here brings
    into view (WP7.42)."""
    if m.dark:
        # In the dark (WP7.62) the walks keep to ground seen, so which sides a walk can bring into view is not
        # known: "no way found from here" would be a guess. Every side counts.
        return set(SIDES)
    out: set[str] = set()
    w, h = m.width, m.height
    v_left, v_right, v_up, v_down = _view(m)
    for x, y in reach:
        if not m.inside(x, y):
            continue
        if y - v_up <= (0 if "up" in m.closed else -1):
            out.add("up")
        if y + v_down >= (h - 1 if "down" in m.closed else h):
            out.add("down")
        if x - v_left <= (0 if "left" in m.closed else -1):
            out.add("left")
        if x + v_right >= (w - 1 if "right" in m.closed else w):
            out.add("right")
        if len(out) == 4:
            break
    return out


def _end_in_view(m: MapMemory, side: str, t: tuple[int, int]) -> bool:
    """The view from ``t`` (``_view``: the light, while ``m`` is dark) shows the end of ``side``: a tile past the
    edge, or its last row or column where no map connects (``_sides_in_view``'s rule, for one tile).

    Since WP7.76 a side is named in the dark only from such a tile. Before, any tile beside unseen ground could
    name it, and the light a tile around the player showed only the next strip of rock: in Rock Tunnel B1F (the
    Terra game of Dec 12, 2026, T15087 to T15484) "The north side of this place has not been seen: (22,11), 33
    steps from here, brings more of it into view." led to (22,11), whose light showed the wall above it, and the
    line moved on to (24,11), 2 steps away, then the next tile, for about 400 turns."""
    v_left, v_right, v_up, v_down = _view(m)
    x, y = t
    if side == "up":
        return y - v_up <= (0 if "up" in m.closed else -1)
    if side == "down":
        return y + v_down >= (m.height - 1 if "down" in m.closed else m.height)
    if side == "left":
        return x - v_left <= (0 if "left" in m.closed else -1)
    return x + v_right >= (m.width - 1 if "right" in m.closed else m.width)


def _unseen_sides(m: MapMemory, reach: set[tuple[int, int]] | dict) -> dict[str, set[tuple[int, int]]]:
    """The ground of ``m`` not seen yet, by side: each tile of the map not seen that lies beyond the
    seen tiles of its column (north or south) or of its row (west or east), given to the side whose
    seen tiles are nearest (north and south first on a tie), and each tile one step past the map's
    edge (``rim``) not seen whose edge tile beside it the planner reaches (``reach``): only there can
    the map lead on, and the way on is known only once the tile past the edge was on screen. A hole
    between seen tiles belongs to no side. (Past an edge of walls, as indoors, nothing counts; nor,
    since WP7.24, past an edge where no other map connects, ``MapMemory.closed``.)

    Since WP7.36 a tile of the map counts only when ``reach`` holds it too (the planner plans over the
    whole map, seen or not): ground no walk from here leads to is no side to go and see. Met in the
    Gemma 4 12B run of Dec 2, 2026 (``runs/20261202-180958_*``): in a pocket of Mt. Moon B2F whose only
    way out is the ladder it came down, "The east side of this place has not been seen: (32,29)" and
    then "The west side ... (16,29)" were given on turns 804 to 854 while none of the 1,034 tiles of
    the four sides could be walked to; on Route 3 the trees of the north-west corner kept "The north
    side ... (11,5)", up to 74 steps away, on turns 553 to 715, while the way north to Route 4 was
    in the same side's unseen ground 10 steps from the player."""
    col_min: dict[int, int] = {}
    col_max: dict[int, int] = {}
    row_min: dict[int, int] = {}
    row_max: dict[int, int] = {}
    for x, y in m.seen:
        col_min[x] = min(col_min.get(x, y), y)
        col_max[x] = max(col_max.get(x, y), y)
        row_min[y] = min(row_min.get(y, x), x)
        row_max[y] = max(row_max.get(y, x), x)
    out: dict[str, set[tuple[int, int]]] = {s: set() for s in SIDES}
    edge = _dark_edge(m, reach) if m.dark else None
    for y in range(m.height):
        for x in range(m.width):
            if (x, y) in m.seen or ((x, y) not in reach and (edge is None or (x, y) not in edge)):
                continue
            gaps = []
            if x in col_min and y < col_min[x]:
                gaps.append((col_min[x] - y, 0, "up"))
            if x in col_max and y > col_max[x]:
                gaps.append((y - col_max[x], 1, "down"))
            if y in row_min and x < row_min[y]:
                gaps.append((row_min[y] - x, 2, "left"))
            if y in row_max and x > row_max[y]:
                gaps.append((x - row_max[y], 3, "right"))
            if gaps:
                out[min(gaps)[2]].add((x, y))
    for x in range(m.width):
        for y, inner, side in ((-1, 0, "up"), (m.height, m.height - 1, "down")):
            if side not in m.closed and (x, y) not in m.rim and (x, inner) in reach:
                out[side].add((x, y))
    for y in range(m.height):
        for x, inner, side in ((-1, 0, "left"), (m.width, m.width - 1, "right")):
            if side not in m.closed and (x, y) not in m.rim and (inner, y) in reach:
                out[side].add((x, y))
    return out


def _dark_edge(m: MapMemory, reach) -> set[tuple[int, int]]:
    """While ``m`` is dark (WP7.62) the planner walks only over ground seen (``WayReader.read(seen=...)``), so
    ``reach`` holds no tile not seen: the ground not seen that counts is then each tile not seen beside one the
    planner reaches, the edge of the dark that a step from the light can show."""
    out = set()
    for x, y in reach:
        for dx, dy in DIRECTIONS.values():
            t = (x + dx, y + dy)
            if t not in m.seen and m.inside(*t):
                out.add(t)
    return out


class _Window:
    """How much of a set of ground not seen the screen shows around a tile, a map tile counting 1 and
    a rim tile ``MIN_GAIN`` (so a screen that shows the tile past an edge the planner reaches is always
    worth a walk: only then is a way on there known): a table of sums over the map and its rim, so
    each tile costs four lookups."""

    def __init__(self, m: MapMemory, tiles: set[tuple[int, int]]):
        self.w, self.h = m.width + 2, m.height + 2          # the rim tile at x = -1 is column 0
        sums = [[0] * (self.w + 1) for _ in range(self.h + 1)]
        for x, y in tiles:
            sums[y + 2][x + 2] = 1 if m.inside(x, y) else MIN_GAIN
        for j in range(1, self.h + 1):
            run = 0
            for i in range(1, self.w + 1):
                run += sums[j][i]
                sums[j][i] = run + sums[j - 1][i]
        self.sums = sums
        self.view = _view(m)
        self.least = min(MIN_GAIN, sums[self.h][self.w])
        if m.dark:
            # a dark place shows a tile or so around the player (WP7.62): one tile of it brought into view is a
            # side to see (in a corridor only the tile straight ahead is ground beside the light)
            self.least = min(self.least, 1)
        """The gain a tile must bring to name the side from it: ``MIN_GAIN``, or all of the set when it
        weighs less (WP7.56). A room's last few tiles never on screen, such as the end of a corridor with a
        door in it, are still a side to go and see: in the Qwen 4 game of Dec 6, 2026 (T7465) the north
        end of S.S. Anne 2F's corridor, (30,2) and (30,3), was left out because it was two tiles, and the
        captain's door there was never found."""

    def count(self, x: int, y: int) -> int:
        """Tiles of the set on screen with the player at (x, y)."""
        v_left, v_right, v_up, v_down = self.view
        x0, x1 = max(x - v_left + 1, 0), min(x + v_right + 1, self.w - 1)
        y0, y1 = max(y - v_up + 1, 0), min(y + v_down + 1, self.h - 1)
        if x0 > x1 or y0 > y1:
            return 0
        s = self.sums
        return s[y1 + 1][x1 + 1] - s[y0][x1 + 1] - s[y1 + 1][x0] + s[y0][x0]


def _near_walked(m: MapMemory) -> set[tuple[int, int]]:
    """The tiles within ``WALKED_NEAR`` of a tile stood on."""
    r = WALKED_NEAR
    return {(sx + dx, sy + dy) for sx, sy in m.stood for dx in range(-r, r + 1) for dy in range(-r, r + 1)}


def _rows(tiles: set[tuple[int, int]]) -> list[set[tuple[int, int]]]:
    """``tiles`` in groups of neighbours, corners included, first in reading order first (WP7.83: Route 23's badge guard
    stands at (10..12,148) and (13..14,149))."""
    out, left = [], sorted(tiles, key=lambda t: (t[1], t[0]))
    while left:
        group = {left.pop(0)}
        while (more := [t for t in left if any(_cheb(t, g) <= 1 for g in group)]):
            group.update(more)
            left = [t for t in left if t not in group]
        out.append(group)
    return out


def _patches(tiles: set[tuple[int, int]]) -> list[set[tuple[int, int]]]:
    """The groups of side-by-side tiles (up, down, left, right) of ``tiles``, of ``MIN_PATCH`` or more."""
    out, left = [], set(tiles)
    while left:
        todo = [left.pop()]
        group = set(todo)
        while todo:
            cx, cy = todo.pop()
            for dx, dy in DIRECTIONS.values():
                n = (cx + dx, cy + dy)
                if n in left:
                    left.discard(n)
                    group.add(n)
                    todo.append(n)
        if len(group) >= MIN_PATCH:
            out.append(group)
    return out


def _cover(t: tuple[int, int], patch: set[tuple[int, int]]) -> int:
    """Tiles of ``patch`` that standing on ``t`` would count as walked."""
    r = WALKED_NEAR
    return sum((t[0] + dx, t[1] + dy) in patch for dx in range(-r, r + 1) for dy in range(-r, r + 1))


def _exit_words(g: "_Group") -> str:
    """An exit as the subject of a sentence: ``the north edge at x=12..13``, ``the door at (6,7)``."""
    return "the " + g.label() if g.kind == K_EDGE else g.untried_label()


WALK_THROUGH = " (walk_to goes through)"
"""After the press of an exit mat or side stairs, the only exits whose line names the exit's own tile as the one to stand
on (WP7.79): a walk_to that tile presses that way itself and leaves, from afar and from the mat, while one to the tile
before a door or to a map edge stops there. Luna sent walk_to (11,20), UP and a walk further up Victory Road 1F at T48479,
left the cave, and came back to boulders put back (the same at T47538 and T47621). Only in the texts with the planner's
walks and not when the player stands on it: a player with buttons needs the press and no more."""


def _use_words(kind: str, press: str | None) -> str:
    """The press that goes through an exit from the tile it is used from."""
    p = str(press).upper()
    return {K_DOOR: f"then walk {p} into it", K_ENTRANCE: f"then step {p} onto it",
            K_EDGE: f"then {p} crosses it"}.get(kind, f"then press {p}")


def _exit_reached(g: "_Group", reach: set[tuple[int, int]]) -> bool:
    """The planner once found a walk to where exit ``g`` is used from (for another place)."""
    for x, y in g.tiles:
        if g.kind == K_DOOR:
            if (x, y + 1) in reach:
                return True
        elif g.kind == K_ENTRANCE:
            if any((x + dx, y + dy) in reach for dx, dy in DIRECTIONS.values()):
                return True
        elif (x, y) in reach:
            return True
    return False


def _sides_by_size(sides: dict[str, set], m: MapMemory) -> list[str]:
    """The sides with ground not seen, in this order (WP7.18): first those whose map edge the player
    has not crossed (an edge used or arrived through is where the player has been, the way back, not
    the way on), then those with tiles past an edge the planner reaches not seen yet (only there can
    the place lead on), then the most tiles first (rim tiles count one each here: their weight only
    makes a screen that shows one worth a walk; north, south, west, east on a tie). By size alone, a
    walker two thirds up Route 1 was sent to its west side, 124 tiles of trees no walk reaches, before
    the 51 of the north with the way on. (The sides whose ground not seen weighs less than ``MIN_GAIN``,
    ``_small_side``, are picked from after ground not walked since WP7.56: ``_Finder.side``.)"""
    def rank(s: str):
        return _side_standing(sides, m, s) + (-len(sides[s]), SIDES.index(s))
    return sorted((s for s in SIDES if sides[s]), key=rank)


def _small_side(tiles: set[tuple[int, int]], m: MapMemory) -> bool:
    """A side's ground not seen weighs less than ``MIN_GAIN`` (map tiles 1, rim tiles ``MIN_GAIN``, as
    ``_Window``): before WP7.56 no tile could bring enough of it on screen to name it. Since then it is
    named after ground not walked and before another place (``Explorer.target``, ``_Finder._left_of``):
    the last tiles of a corner are no reason to leave ground with more to see, nor a room with a door
    not seen."""
    return sum(1 if m.inside(*t) else MIN_GAIN for t in tiles) < MIN_GAIN


def _side_standing(sides: dict[str, set], m: MapMemory, s: str) -> tuple[bool, bool]:
    """The first two keys of ``_sides_by_size`` for side ``s``: (its edge was crossed, it has no tile
    past an edge not seen yet); smaller is better."""
    crossed = any(e.kind == K_EDGE and (e.used or e.came_from) and e.direction == s for e in m.exits.values())
    return crossed, all(m.inside(*t) for t in sides[s])


def _edge_seen(m: MapMemory, side: str) -> bool:
    """More than half of the line along ``side``'s edge of ``m`` was on screen (WP7.31): of the map's
    last row or column there, the tiles seen with, where another map may connect (not ``closed``), the
    tile just past them (``rim``) seen too. Its ground left is then a part of a side seen, not a side
    not seen: Pallet Town's north after the player had crossed it, with 17 of its 24 columns seen past
    the edge and 15 tiles of the two top corners left. From the memory only."""
    across = side in ("up", "down")
    n = m.width if across else m.height
    edge = {"up": 0, "down": m.height - 1, "left": 0, "right": m.width - 1}[side]
    past = edge + DIRECTIONS[side][1 if across else 0]
    seen = 0
    for i in range(n):
        tile, beyond = ((i, edge), (i, past)) if across else ((edge, i), (past, i))
        if tile in m.seen and (side in m.closed or beyond in m.rim):
            seen += 1
    return 2 * seen > n


class _StopWays:
    """The planner's walks from where the player stands for the lists of ``text`` and ``untried_text``
    and for the target (WP7.19), when stops are in force on the map: ``base``, the walks with the tiles
    the memory last saw a person or thing on closed as well (someone off the screen is no body the
    planner knows of: in Viridian City the old man lying at (21,11), next to his stop at (22,11), was
    walked through by every plan made from further than the screen), and ``free``, the same with the
    stops' tiles closed too. What ``base`` reaches and ``free`` does not lies past a stop. With no stop
    in force (or none ``base`` reaches) all three are ``ways``."""

    def __init__(self, m: MapMemory, ways: Distances, stops: list[tuple[int, int]], graph: dict):
        self.m, self.ways, self._graph = m, ways, graph
        self.stops: list[tuple[int, int]] = []
        self.past: dict[tuple[int, int], set[tuple[int, int]]] = {}
        """By stop in force: the tiles found only past it, at this reading and earlier ones (a walk the
        planner finds around it now may cross people it cannot see from here: ``Explorer._stop_ways``)."""
        self.base = self.free = ways
        self._from: dict[tuple[int, int], Distances] = {}
        self._behind: dict[frozenset, set[tuple[int, int]]] = {}
        if not stops:
            return
        here = ways.start
        self._people = tuple(t for p in m.people.values() if not p.gone and (t := (p.x, p.y)) != here
                             and m.inside(*t) and t not in stops)
        self.base = self._closed(()) if self._people else ways
        self.stops = [t for t in stops if self.base.tiles.get(t)]
        if self.stops:
            self.free = self._closed(self.stops)

    def _closed(self, stops) -> Distances:
        terrain = copy.copy(self.ways.terrain)
        terrain.bodies = tuple(self.ways.terrain.bodies) + tuple(Body(t, t, 0) for t in self._people + tuple(stops))
        return Distances(terrain, self.ways.start, self.ways.elevation, self._graph)

    def behind(self, stop: tuple[int, int]) -> set[tuple[int, int]]:
        """The tiles the walks reach only over ``stop`` or the stops in force beside it in its row: those
        that showed the same message (WP7.54). Closed one at a time, the five tiles of Route 23's Cascade
        Badge guard row (WP7.52) each had nothing behind them, since the walk went round through the next
        one, so the route north of the guard stayed in what the planner reached there and "In Route 23 ...:
        the north side has not been seen" was the target from Viridian City while the row held."""
        row = self._row(stop)
        if row not in self._behind:
            free = self.free if len(row) == len(self.stops) else self._closed(sorted(row))
            self._behind[row] = {t for t in self.base.tiles
                                 if t not in free.tiles and t not in row and self.m.inside(*t)}
        return self._behind[row]

    def _row(self, stop: tuple[int, int]) -> frozenset[tuple[int, int]]:
        info = self.m.stop_info.get(stop)
        if info is None or info.text is None:
            return frozenset({stop})
        return frozenset(s for s in self.stops if s == stop or ((i := self.m.stop_info.get(s)) is not None
                                                                and i.text == info.text))

    def from_stop(self, stop: tuple[int, int]) -> Distances:
        """The walks from the stop's tile, people as in ``base`` (any shortest walk through it is as
        long as the walk to it and the walk on from it)."""
        if stop not in self._from:
            self._from[stop] = Distances(self.base.terrain, stop, self.base.tiles[stop][0][1], self._graph)
        return self._from[stop]

    def find(self, way_of) -> tuple[Way | None, tuple[int, int] | None]:
        """(the walk ``way_of(distances)`` finds with the stops closed, None) or, when only a walk
        over a stop reaches it, (None, that stop); (None, None) when there is no walk at all. A target
        only the tiles of people off the screen close keeps the planner's walk (``ways``). A walk that
        ends on a tile some earlier reading found only past a stop (``past``) counts as over it."""
        w = way_of(self.free)
        if w is not None:
            return w, self.past_stop(w.stand)
        if not self.stops:
            return w, None
        w = way_of(self.base)
        if w is None:
            return way_of(self.ways), None
        total = self.base.tiles.get(w.stand)
        for s in self.stops:
            on = self.from_stop(s).tiles.get(w.stand)
            if total and on and self.base.tiles[s][0][0] + on[0][0] == total[0][0]:
                return None, s
        return None, self.stops[0]

    def past_stop(self, tile: tuple[int, int]) -> tuple[int, int] | None:
        """The stop in force that ``tile`` was found past (``StopInfo.behind``), or None."""
        return next((s for s, behind in sorted(self.past.items()) if tile in behind), None)

    def is_past(self, tile: tuple[int, int]) -> bool:
        return any(tile in behind for behind in self.past.values())


class _StopSay:
    """The words for a walk a stop closes, in the style of "no way found from here" (WP7.19): in full
    the first time in a text, then short."""

    def __init__(self, ex: "Explorer", m: MapMemory):
        self.ex, self.m = ex, m
        self.said: set[tuple[int, int]] = set()

    def about(self, stop: tuple[int, int]) -> str:
        """``by "I absolutely forbid you from going through here!" (2 times, last 40 turns ago)``."""
        info = self.m.stop_info.get(stop)
        what = f'"{info.text}"' if info is not None and info.text else "a message"
        ago = max(self.ex.acts - self.m.stops.get(stop, self.ex.acts) + 1, 1)
        when = _count(ago, "turn", "turns") + " ago"
        times = info.times if info is not None else 1
        return f"by {what} ({when})" if times == 1 else f"by {what} ({times} times, last {when})"

    def __call__(self, stop: tuple[int, int]) -> str:
        where = f"the way there was stopped at ({stop[0]},{stop[1]})"
        if stop in self.said:
            return where + " too"
        self.said.add(stop)
        return f"{where} {self.about(stop)}"


class _Finder:
    """The candidates of each class of exploration target on the current map (``Explorer.target``),
    and whether a target given before still holds. Reads the memory and ``ways`` only."""

    def __init__(self, ex: "Explorer", m: MapMemory, x: int, y: int, ways: Distances):
        self.ex, self.m, self.at, self.ways = ex, m, (x, y), ways
        self.short = _shortener(m.name)
        # A tile a shortest walk could cross a stop in force on is not offered: ``walk_to`` takes a
        # shortest walk and knows nothing of the script that turned the player back there.
        self.sw = sw = ex._stop_ways(m, ways)
        self.ways = ways = sw.base          # the walks with people off the screen in mind, when stops hold
        self.via = [(ways.tiles[t][0][0], sw.from_stop(t)) for t in sorted(sw.stops)]
        self._sides: dict[str, set[tuple[int, int]]] | None = None
        self._windows: dict[str, _Window] = {}
        self._near: set[tuple[int, int]] | None = None
        self._left: dict = {}          # ``_left_in`` of each place and part, while ``targets_done`` stays
        self.far_left = False          # ``elsewhere`` left out a place with something left, too far away (WP7.89)

    # --- shared ------------------------------------------------------------------------

    def clear(self, tile: tuple[int, int], steps: int) -> bool:
        if self.sw.is_past(tile):
            return False
        return all(not ds.tiles.get(tile) or d + ds.tiles[tile][0][0] > steps for d, ds in self.via)

    def done(self, key: str, cls: int, ident: Any) -> bool:
        """A target like this one ended unreached within ``DONE_ACTS`` acts (for ground: one within
        ``DONE_RADIUS`` tiles)."""
        for k, c, i, _ in self.ex.targets_done:
            if k == key and c == cls and (i == ident or (cls == 3 and _cheb(i, ident) <= DONE_RADIUS)):
                return True
        return False

    def walk(self, tile: tuple[int, int]) -> int | None:
        found = self.ways.tiles.get(tile)
        return found[0][0] if found else None

    def standable(self, t: tuple[int, int]) -> bool:
        """A tile of this map that was seen and is not a door, stairs or mat (stepping onto those
        can take the player away)."""
        e = self.m.exits.get(t)
        return self.m.inside(*t) and t in self.m.seen and (e is None or e.kind == K_EDGE)

    def sides(self) -> dict[str, set[tuple[int, int]]]:
        if self._sides is None:
            self._sides = _unseen_sides(self.m, self.ways.tiles)
        return self._sides

    def window(self, side: str) -> _Window:
        if side not in self._windows:
            self._windows[side] = _Window(self.m, self.sides()[side])
        return self._windows[side]

    def near(self) -> set[tuple[int, int]]:
        if self._near is None:
            self._near = _near_walked(self.m)
        return self._near

    def best(self, cls: int) -> _Pick | None:
        return (self.exit, self.side, self.ground, self.elsewhere, self.part, self.left_here)[cls - 1]()

    def as_good(self, cls: int, left: tuple[int, ...] | None = None, edge: bool = False) -> bool:
        """A target of class ``cls`` or better can be given (WP7.22: what lets one that timed out be set
        aside; ``targets_done`` already holds it). For class 4, ``left`` is the rank of the place given
        (``left_rank``, ``_place_rank``): only a place that ranks as well or better counts (WP7.37; the
        kind alone until then). For class 1, ``edge``: the way out given
        was a map edge, and only another edge counts, since edges come before doors (WP7.25)."""
        if cls == 1 and edge:
            return self.exit(edges_only=True) is not None
        if any(self.best(c) is not None for c in range(1, min(cls, 3) + 1)):
            return True
        if cls >= 4 and self.elsewhere(within=left) is not None:
            return True
        return cls in (5, 6) and self.part() is not None

    def as_good_side(self, side: str, standing: tuple[bool, bool]) -> bool:
        """A way out, or another side whose standing (``_side_standing``) is ``standing`` (that of
        ``side`` when it was given) or better, can be given (WP7.23: what lets a side walked away
        from be set aside; ``targets_done`` already holds it)."""
        if self.exit() is not None:
            return True
        p = self.side()
        return p is not None and p.ident != side and _side_standing(self.sides(), self.m, p.ident) <= standing

    def left_rank(self, key: str) -> tuple[int, int, int] | None:
        """The rank of place ``key`` for a class-4 target, as ``elsewhere`` orders places (``_place_rank``
        of the kind of what it has left, ``_left_in``, and the exits from here to it), or None when it
        has nothing left. The current place: the best of its other parts (WP7.55)."""
        from harness.gen3.places import PlaceGuide       # places.py imports this module
        o = self.ex.maps.get(key)
        if o is None:
            return None
        guide = PlaceGuide(self.ex)
        hops = guide.hops_from(self.m.key)
        if key == self.m.key:
            return self._other_parts_rank(o, guide, hops)
        found = self._left_in(o, guide, hops) if key in hops else None
        return _place_rank(found[0], hops[key]) if found is not None else None

    def _my_part(self) -> int | None:
        """The part of the current place the player stands in, when it is spoken of as parts; else None."""
        book = self.ex.parts
        mp = book.shown(self.m, self.m.key) if book is not None else None
        if mp is None:
            return None
        p = mp.near(self.at)
        return p if p in book.known(self.m, self.m.key) else None

    def _other_parts_rank(self, o: MapMemory, guide, hops) -> tuple[int, int, int] | None:
        """The best rank (``_place_rank``) of the current place's known parts other than the player's that the
        ways used reach and that have something left (WP7.55), or None."""
        mine = self._my_part()
        if mine is None:
            return None
        best = None
        for part in _parts.units(self.ex, o):
            if part is None or part == mine:
                continue
            n = _parts.unit_hops(self.ex, o.key, o, part)
            found = self._left_in(o, guide, hops, part) if n is not None else None
            if found is not None and (best is None or _place_rank(found[0], n) < best):
                best = _place_rank(found[0], n)
        return best

    def aside_better(self, rank: tuple[int, ...]) -> _Pick | None:
        """The best of the places set aside from this place (``targets_done``) that rank better than
        ``rank`` (``left_rank``) and have a walk toward them now, or None (WP7.37). Since WP7.37 a place is
        set aside only for one that ranks as well; one set aside by the older rule, or that has come to
        rank better since, would otherwise stay out for ``DONE_ACTS`` behind a worse one."""
        found = []
        for k, c, ident, _ in self.ex.targets_done:
            if k == self.m.key and c == 4 and (r := self.left_rank(ident)) is not None and r < rank:
                found.append((r, ident))
        for _, ident in sorted(found):
            p = self.elsewhere(only=ident)
            if p is not None:
                return p
        return None

    # --- class 1: a way out not used -----------------------------------------------------

    def exit(self, only: tuple[int, int] | None = None, edges_only: bool = False) -> _Pick | None:
        """The nearest exit seen, neither used, arrived through nor tried, with a walk to it; map
        edges before doors, stairs and mats. ``only``: the exit whose first tile that is.
        ``edges_only``: map edges only (WP7.25)."""
        found = []
        for g in _groups(self.m):
            ident = g.tiles[0]
            if not g.untried or (only is not None and ident != only) \
                    or (edges_only and g.kind != K_EDGE) \
                    or (only is None and self.done(self.m.key, 1, ident)):
                continue
            way = _group_way(g, self.ways)
            if way is None or not self.clear(way.stand, way.steps):
                continue
            found.append((g.kind != K_EDGE, way.steps, ident[1], ident[0], g, way))
        if not found:
            return None
        *_, g, way = min(found, key=lambda f: f[:4])
        label = g.label(walk=_walked(way) > 0)
        text = (f"A way out of here you have not used: the {label}{'; ' if ', press' in label else ', '}"
                f"{_exit_mark(g, way, self.at)}.")
        press = g.direction if g.kind == K_EDGE else way.press
        return _Pick(1, g.tiles[0], way.stand, _walked(way), text, press)

    # --- class 2: a side not seen ----------------------------------------------------------

    def side(self, only: tuple[str, tuple[int, int]] | None = None, of: str | None = None,
             part: bool = False, small: bool = False) -> _Pick | None:
        """The first side (``_sides_by_size``) with ground not seen that some tile brings ``MIN_GAIN``
        tiles of on screen; of the tiles that bring at least half as many as the best one, the nearest
        by walk, then the one that brings the most. A tile is ``TARGET_MIN_STEPS`` or more away, or
        nearer (1 step or more) when its screen shows tiles past the map's edge not seen yet, where a
        way on can be (WP7.22); a side with only tiles 2 steps away is still named with one of them
        (WP7.18). ``only``: (side, tile), that tile while it shows any. ``of``: that side only, picked
        from where the player is now (WP7.23: a side target the player has gone past). ``part``: the
        sides whose edge line was mostly on screen (``_edge_seen``, class 5) instead of the others
        (WP7.31). ``small``: the sides whose ground not seen weighs less than ``MIN_GAIN``
        (``_small_side``) instead of the others; ``target`` asks for them after ground not walked and
        before another place (WP7.56). Neither ``of`` nor ``part`` tells the two apart."""
        if only is not None:
            side, t = only
            steps = self.walk(t)
            if steps is None or not self.clear(t, steps) or not self.window(side).count(*t) \
                    or (self.m.dark and not _end_in_view(self.m, side, t)):
                return None
            return self._side_pick(side, t, steps, part)
        for side in _sides_by_size(self.sides(), self.m):
            if (of is not None and side != of) or _edge_seen(self.m, side) != part \
                    or self.done(self.m.key, 5 if part else 2, side):
                continue
            if of is None and not part and _small_side(self.sides()[side], self.m) != small:
                continue
            win = self.window(side)
            past = [t for t in self.sides()[side] if not self.m.inside(*t)]
            edge = _Window(self.m, set(past)) if past else None
            cands, close = [], []
            for t, found in self.ways.tiles.items():
                steps = found[0][0]
                if t == self.at or steps < 1 or not self.standable(t):
                    continue
                gain = win.count(*t)
                if gain < win.least or not self.clear(t, steps):
                    continue
                if self.m.dark and not _end_in_view(self.m, side, t):
                    continue        # WP7.76: in the dark only a tile whose light reaches the side's end shows it
                # in the dark (WP7.62) the light shows a tile or so: the edge of it is often a step away
                if steps >= TARGET_MIN_STEPS or (edge is not None and edge.count(*t)) or self.m.dark:
                    cands.append((steps, -gain, t[1], t[0]))
                elif _cheb(t, self.at) >= 2:
                    close.append((steps, -gain, t[1], t[0]))
            cands = cands or close      # only 2 steps on: still this side, not another one behind you
            if not cands:
                continue
            need = max(win.least, (-min(c[1] for c in cands) + 1) // 2)
            steps, _, ty, tx = min(c for c in cands if -c[1] >= need)
            return self._side_pick(side, (tx, ty), steps, part)
        return None

    def _side_pick(self, side: str, t: tuple[int, int], steps: int, part: bool = False) -> _Pick:
        text = (f"{'Part of the' if part else 'The'} {SIDE_WORDS[side]} side of this place has not been seen: "
                f"({t[0]},{t[1]}), {_steps_words(steps)} from here{_of_you(self.at, t, steps)}, brings more of "
                f"it into view.")
        return _Pick(5 if part else 2, side, t, steps, text, front=_front(self.m, side))

    # --- class 5: the part left of a side seen (WP7.31) -------------------------------------------

    def part(self) -> _Pick | None:
        """``side`` for the sides whose edge line was mostly on screen: what is left of them comes after
        every other class."""
        return self.side(part=True)

    # --- class 3: ground seen and not walked ---------------------------------------------------

    def ground(self, only: tuple[int, int] | None = None) -> _Pick | None:
        """In the nearest patch (``MIN_PATCH`` tiles or more) of ground seen, reachable and further
        than ``WALKED_NEAR`` from every tile stood on, the nearest tile by walk of those that cover at
        least half as much of the patch (within ``WALKED_NEAR``) as the best one; ``TARGET_MIN_STEPS``
        or more away. ``only``: that tile while it is still such ground."""
        near = self.near()
        if only is not None:
            steps = self.walk(only)
            if steps is None or only in near or not self.clear(only, steps):
                return None
            return self._ground_pick(only, steps)
        tiles = {t for t in self.ways.tiles if self.standable(t) and t not in near
                 and not self.done(self.m.key, 3, t)}
        best = None
        for patch in _patches(tiles):
            cands = [(self.walk(t), t) for t in patch]
            cands = [(s, t) for s, t in cands if s >= TARGET_MIN_STEPS and self.clear(t, s)]
            if not cands:
                continue
            covers = {t: _cover(t, patch) for _, t in cands}
            need = (max(covers.values()) + 1) // 2
            pick = min((s, t[1], t[0]) for s, t in cands if covers[t] >= need)
            if best is None or pick < best:
                best = pick
        if best is None:
            return None
        steps, ty, tx = best
        return self._ground_pick((tx, ty), steps)

    def _ground_pick(self, t: tuple[int, int], steps: int) -> _Pick:
        text = f"Ground you have not walked: ({t[0]},{t[1]}), {_steps_words(steps)} from here{_of_you(self.at, t, steps)}."
        return _Pick(3, t, t, steps, text)

    # --- class 6: what else is left here (WP7.79) ---------------------------------------------

    def left_here(self) -> _Pick | None:
        """A floor switch not pressed, ground closed again (``lefthere``), unless the player left it as it is for
        ``TARGET_ACTS`` acts."""
        left = self.ex.left_here(self.m.key, *self.at)
        if left is None or self.done(self.m.key, 6, left.state):
            return None
        return _Pick(6, left.state, left.tile, self.walk(left.tile) or 0, f"Left here: {left.words(self.ex.acts)}.")

    # --- class 4: elsewhere ----------------------------------------------------------------

    def elsewhere(self, only: str | None = None, within: tuple[int, ...] | None = None) -> _Pick | None:
        """The other place that ranks first (``_place_rank``: the exits over the ways used, with
        ``KIND_EXITS`` more per kind down from a way out not used; then the kind, the exits, the latest
        visited) with a way out not used, a side not seen or ground not walked that the planner once
        reached there (``MapMemory.reach``), and the exit of this place toward it with the walk to it.
        ``only``: that place. ``within``: only places that rank as well as this (``left_rank``) or
        better (WP7.37)."""
        from harness.gen3.places import PlaceGuide       # places.py imports this module
        guide = PlaceGuide(self.ex)
        here = self.m.key
        hops = guide.hops_from(here)
        rows = []
        far = []
        mine = self._my_part()
        for o in self.ex.maps.values():
            if (o.key == here and mine is None) or o.key not in hops or not o.seen \
                    or (only is not None and o.key != only) or (only is None and self.done(here, 4, o.key)):
                continue
            for part in _parts.units(self.ex, o):        # of a place of several parts, each part reached (WP7.43)
                if o.key == here and (part is None or part == mine):
                    continue           # this place's other parts (WP7.55), never the one the player is in
                n = hops[o.key] if part is None else _parts.unit_hops(self.ex, here, o, part)
                if n is not None and n > NEAR_EXITS and o.key != here:
                    far.append((o, part))      # named only once the player is near it again (WP7.89)
                    continue
                found = self._left_in(o, guide, hops, part) if n is not None else None
                if found is not None and (within is None or _place_rank(found[0], n) <= within):
                    rows.append((_place_rank(found[0], n), -o.visit, o.key, -1 if part is None else part, o, found, n))
        rows.sort(key=lambda r: r[:4])      # rank (WP7.19, WP7.24, WP7.38), then the latest visited
        for _, _, _, part, o, (kind, left), n in rows:
            best = None
            goal = {o.key} if part < 0 else {(o.key, part)}
            for _, link in guide.toward(here, goal):
                if link.kind == K_EDGE:
                    found = [w for w in (self.ways.edge_way(link.tiles, link.direction),) if w is not None]
                else:
                    found = [w for w in (self.ways.way(t) for t in link.tiles) if w is not None]
                for w in found:
                    if self.clear(w.stand, w.steps) and (best is None or w.steps < best[1].steps):
                        best = (link, w)
            if best is None:
                continue
            link, way = best
            pick = self._elsewhere_pick(o, n, link, way, left, None if part < 0 else part)
            pick.way_out, pick.left = kind == 1, kind
            return pick
        if only is None and within is None and not self.far_left:
            self.far_left = any(self._left_in(o, guide, hops, part) is not None for o, part in far)
        return None

    def nothing_here(self) -> _Pick:
        """``NOTHING_HERE`` as the target (kind ``nothing``: no walk; an explore finds no target), when only places
        more than ``NEAR_EXITS`` exits away have something left (WP7.89). With what was left alone here (class 6
        set aside), and in the dark, in the words of ``_elsewhere_pick``."""
        lead = f"Nothing left to explore here that the light shows" if self.m.dark else NOTHING_HERE
        here = self.ex.left_here(self.m.key, *self.at)
        if here is not None:
            lead = f"Left here: {here.words(self.ex.acts)}. Apart from that, n{lead[1:]}"
        return _Pick(7, None, self.at, 0, f"{lead}.")

    def _elsewhere_pick(self, o: MapMemory, n: int, link, way: Way, left: str, part: int | None = None) -> _Pick:
        press = link.direction if link.kind == K_EDGE else way.press
        if link.kind == K_EDGE:
            words = f"the {link.label}"
        else:
            word = exit_word(link.kind, getattr(link, "direction", None))
            words = f"the {word} at ({link.tiles[0][0]},{link.tiles[0][1]})"
        walked = _walked(way)
        if walked == 0:
            walk = "where you stand"
        else:
            walk = f"{_steps_words(walked)} from here"
            if way.stand not in link.tiles or len(link.tiles) > 1:
                walk += f" to ({way.stand[0]},{way.stand[1]})"
            walk += _of_you(self.at, way.stand, walked)
        through = f"through {words}, {walk}, {_use_words(link.kind, press)}"
        if walked and link.kind in (K_MAT, K_STAIRS):
            through += "; " + WALK_THROUGH.strip(" ()")          # WP7.79
        if n > 1:
            through = f"{n} exits away, first {through}"
        # in the dark the light shows too little to name a side here (WP7.76, ``_end_in_view``)
        lead = "Nothing left here that the light shows" if self.m.dark else "Nothing left here"
        here = self.ex.left_here(self.m.key, *self.at)
        if here is not None:              # left alone for ``TARGET_ACTS`` acts: said, never as nothing (WP7.79)
            lead = f"Left here: {here.words(self.ex.acts)}. Apart from that, n{lead[1:]}"
        text = f"{lead}. In {_parts.unit_name(self.ex, o, part, self.short)} ({through}): {left}."
        return _Pick(4, o.key, way.stand, walked, text, press)

    def way_out_in(self, key: str) -> bool:
        """Place ``key`` has a way out not used for the target (``_left_in`` class 1)."""
        from harness.gen3.places import PlaceGuide       # places.py imports this module
        o = self.ex.maps.get(key)
        if o is None:
            return False
        guide = PlaceGuide(self.ex)
        hops = guide.hops_from(self.m.key)
        if key not in hops:
            return False
        found = self._left_in(o, guide, hops)
        return found is not None and found[0] == 1

    def _left_in(self, o: MapMemory, guide, hops: dict[str, int], part: int | None = None) -> tuple[int, str] | None:
        """What place ``o`` still has for the target, as (its class, 1 to 3, and a few words), judged
        by what the planner once reached there (``reach``) without crossing a stop in force (WP7.19),
        or None. Of a place of several parts, only the parts the ways used reach (``part``: that one)
        count (WP7.43)."""
        memo = (o.key, part, id(self.ex.targets_done), len(self.ex.targets_done))
        if memo not in self._left:
            self._left[memo] = self._left_of(o, guide, hops, part)
        return self._left[memo]

    def _left_of(self, o: MapMemory, guide, hops: dict[str, int], part: int | None) -> tuple[int, str] | None:
        behind, reach = self.ex._past_stops(o)
        reach = guide.reached_tiles(self.m.key, o.key, reach)
        if part is not None:
            mp = self.ex.parts.of(o.key)
            reach = {t for t in reach if mp.part_of(t) == part}
            if not reach and part in guide.reached_parts(self.m.key).get(o.key, {}):
                # A part the ways used reach whose ground the planner's latest reading there did not (WP7.55):
                # another part of the place the player is in (``reach`` holds only the walks from where the
                # player stands), or of a place last left from another part. The part's own ground, all of it
                # mutually walkable, stands for those walks.
                reach = set(self.ex.parts.ground_of(o.key, part)) - behind
        if not reach:
            return None
        groups = [g for g in _groups(o) if g.untried and _exit_reached(g, reach) and not self.done(o.key, 1, g.tiles[0])]
        groups.sort(key=lambda g: g.kind != K_EDGE)
        if groups:
            return 1, f"{_exit_words(groups[0])} has not been used"
        stand = {t for t in reach & o.seen if (e := o.exits.get(t)) is None or e.kind == K_EDGE}
        sides = _unseen_sides(o, reach)

        def side_left(small: bool) -> tuple[int, str] | None:
            for side in _sides_by_size(sides, o):
                if _edge_seen(o, side) or _small_side(sides[side], o) != small:
                    continue      # only a part of it left: nothing to go there for (WP7.31)
                win = _Window(o, sides[side])
                if not self.done(o.key, 2, side) and any(win.count(*t) >= win.least
                                                         and (not o.dark or _end_in_view(o, side, t)) for t in stand):
                    return 2, f"the {SIDE_WORDS[side]} side has not been seen"
            return None

        found = side_left(False)
        if found is not None:
            return found
        if o.indoors:         # every tile of a room was on screen: walking it shows nothing new (WP7.24)
            return side_left(True)
        near = _near_walked(o)
        patches = _patches({t for t in stand if t not in near and not self.done(o.key, 3, t)})
        if not patches:
            return side_left(True)        # the last tiles of a side, after ground (WP7.56)
        back = [link.tiles[0] for link in guide.links_of(o.key) if hops.get(link.dest) == hops[o.key] - 1]
        ax, ay = back[0] if back else min(o.stood or o.seen, key=lambda t: (t[1], t[0]))
        tx, ty = min((t for p in patches for t in p), key=lambda t: (abs(t[0] - ax) + abs(t[1] - ay), t[1], t[0]))
        return 3, f"ground not walked near ({tx},{ty})"

    # --- a target given before -----------------------------------------------------------

    def keep(self, held: _Held) -> tuple[_Pick | None, str]:
        """The target given before, with its walk as it is now, or None and why it ended:
        ``timeout`` (given in ``TARGET_ACTS`` acts), ``reached`` (the player stands on it or beside it,
        or what it named is no longer there to see, walk or use), ``away`` (a side or ground walked
        away from: ``_Held.away``), ``stopped`` (only a recent stop closes the walk),
        ``unreachable`` or ``passed`` (a side whose tile the player has gone past toward the side, and
        that side picked from here is another tile: WP7.23)."""
        if self.passed(held):
            return None, "passed"
        if held.shown >= TARGET_ACTS and held.last != self.ex.acts:
            return None, "timeout"
        p, why = self._again(held)
        if p is None and why == "unreachable" and self.via:
            via, self.via = self.via, []          # would it be there but for the stops?
            try:
                if self._again(held)[0] is not None:
                    why = "stopped"
            finally:
                self.via = via
        if p is not None and held.cls in (2, 3, 5) and held.away(self.ex.acts, p.steps):
            return None, "away"
        return p, why

    def passed(self, held: _Held) -> bool:
        """A side target whose tile the player has gone past toward that side (north of it for the
        north side, and so on), where that side picked from here (``side(of=...)``) is another tile
        (WP7.23). In the Qwen 3.6 run of Nov 30, 2026 the north of Route 1 was named from (12,25) for
        50 turns, also with the player at (17,22): what (12,25) still showed was 9 tiles of trees to
        the west, and the rows to the north were in no screen it named."""
        if held.cls not in (2, 5) or self.at == held.tile or not _past(self.at, held.tile, held.ident):
            return False
        if not self.window(held.ident).count(*held.tile):
            return False                  # nothing of it left there: ended as reached
        again = self.side(of=held.ident, part=held.cls == 5)
        return again is not None and again.tile != held.tile

    def _again(self, held: _Held) -> tuple[_Pick | None, str]:
        """``keep`` without the count of acts: the target as it is now, or None and why."""
        if held.cls == 1:
            g = next((g for g in _groups(self.m) if g.tiles[0] == held.ident), None)
            if g is None or not g.untried:
                return None, "reached"
            p = self.exit(only=held.ident)
        elif (held.cls == 3 and _cheb(self.at, held.tile) <= 1) or (held.cls in (2, 5) and self.at == held.tile):
            return None, "reached"      # a side: only on it, since it may be named 1 step away (WP7.22)
        elif held.cls in (2, 5):
            if not self.window(held.ident).count(*held.tile) or _edge_seen(self.m, held.ident) != (held.cls == 5):
                return None, "reached"  # nothing left there, or its edge line now seen: a part (WP7.31)
            p = self.side(only=(held.ident, held.tile), part=held.cls == 5)
        elif held.cls == 3:
            if held.tile in self.near():
                return None, "reached"
            p = self.ground(only=held.tile)
        elif held.cls == 6:
            p = self.left_here()
            if p is None:
                return None, "reached"
        else:
            from harness.gen3.places import PlaceGuide       # places.py imports this module
            o = self.ex.maps.get(held.ident)
            guide = PlaceGuide(self.ex)
            hops = guide.hops_from(self.m.key)
            if o is not None and o.key == self.m.key:          # another part of this place (WP7.55)
                if self._other_parts_rank(o, guide, hops) is None:
                    return None, "reached"
            elif o is None or o.key not in hops or self._left_in(o, guide, hops) is None:
                return None, "reached"
            elif hops[o.key] > NEAR_EXITS:
                return None, "far"          # named again once the player is near it (WP7.89); not set aside
            p = self.elsewhere(only=held.ident)
        return (p, "") if p is not None else (None, "unreachable")


MAP_SIGN_CHARS = 32
"""A sign's text on the text map's memory rendering is cut near this many characters."""
_COORDS = re.compile(
    r"[(\[]\s*(\d+)\s*,\s*(\d+)\s*[)\]]"
    r"|(?<![\d.,])(\d+),(\d+)(?![\d,])"
    r"|(?<![^\W\d_])x\s*[=:]\s*(\d+)\s*,?\s*(?:and\s+)?y\s*[=:]\s*(\d+)(?!\d)", re.I)
"""A coordinate in a goal's text: ``(5,14)``, ``( 5, 14 )``, ``[5,14]``, ``5,14`` (no space) or
``x=5 y=14`` (also ``x=5, y=14``, ``x:5 y:14``). Not ``5, 14`` (``turn 3, 4 times``) nor a range
(``x=12..13``). ``[5,14]`` and ``x=5 y=14`` since WP7.26."""


def coords_in(text: str) -> list[tuple[int, int]]:
    """The coordinates a text (a goal) names (``_COORDS``), each once, in the order written. The one
    parser for ``Explorer.place_of`` and ``spots.spot_text``."""
    out: list[tuple[int, int]] = []
    for groups in _COORDS.findall(text or ""):
        x, y = next((a, b) for a, b in zip(groups[::2], groups[1::2]) if a)
        tile = (int(x), int(y))
        if tile not in out:
            out.append(tile)
    return out


_OF_PLACE = re.compile(r"\s*,?\s*(?:on|in|of|at|inside)\s+(?:the\s+)?", re.I)


def tied_place(text: str, maps) -> MapMemory | None:
    """The place of ``maps`` the text gives its coordinates in: named right after one ("the floor switch at (20,16) on
    Victory Road - 1F (south part)"); None when none is, or two coordinates are given in different places. Whatever else
    the text names or the memory holds at those numbers, this is the place meant (item 109: that goal of Luna's, T52005,
    which also names Victory Road - 2F, was tagged "[in Viridian City]" and read "(In Viridian City, (20,16) is a sign that
    says ...)" for 100 turns)."""
    maps, found = list(maps), {}
    for hit in _COORDS.finditer(text or ""):
        after = _OF_PLACE.match(text, hit.end())
        if after is None:
            continue
        rest = text[after.end():]
        named = _named_in(rest, maps)
        if named and any(_folded(rest).startswith(_folded(w)) for w in (named[0].name.split(" - ")[0],
                                                                        named[0].name.split(" - ")[-1])):
            found[named[0].key] = named[0]
    return next(iter(found.values())) if len(found) == 1 else None


_FLOOR = re.compile(r"(?<![\w-])(?:B?\d{1,2}F)(?!\w)", re.I)


def floor_named(text: str, maps, at: str | None) -> MapMemory | None:
    """The floor a text names by its bare number ("the 2F floor switch at (2,19)") of the area of the place labelled
    ``at``, when no place is named by its label, no other area either, one floor only, and every coordinate of the text lies
    inside it; else None (item 131: that goal of Luna's, written of Victory Road - 2F, was tagged "[in Victory Road - 1F]"
    and read "(Here in Victory Road - 1F, (2,19) is off screen now; no way found from here ...)" on 1F, T56318 on)."""
    floors = {f.upper() for f in _FLOOR.findall(text or "")}
    coords = coords_in(text)
    area, sep, _ = (at or "").partition(" - ")
    maps = list(maps)
    if len(floors) != 1 or not coords or not sep or _named_in(text, maps):
        return None
    folded = _folded(text)
    if any(other != area and re.search(_label_pattern(other), folded) for other in {m.name.split(" - ")[0] for m in maps}):
        return None
    floor = floors.pop()
    found = [m for m in maps if m.name.partition(" - ")[0] == area and m.name.partition(" - ")[2].upper() == floor]
    return found[0] if len(found) == 1 and all(found[0].inside(*c) for c in coords) else None


def _named_before(text: str, named: list[MapMemory]) -> MapMemory | None:
    """Of the places a text names, the one named last before its first coordinate, when that tile lies inside it; else
    None (item 122: Luna's goal "Find a reliable route from Route 22 - North Entrance through Route 23 to Victory Road -
    3F, then press the floor switch at (7,7) in the north part" read "(In Route 22 - North Entrance, (7,7) is ground you
    have walked on.)" on 92 prompts)."""
    first = _COORDS.search(text or "")
    before = text[:first.start()] if first else ""
    last = None
    for m in named:
        at = [h.start() for h in re.finditer(_label_pattern(m.name), _folded(before))]
        if at and (last is None or at[-1] > last[0]):
            last = (at[-1], m)
    coords = coords_in(text)
    return last[1] if last is not None and coords and last[1].inside(*coords[0]) else None


def _label_pattern(name: str) -> str:
    """A place's label as a text may write it: its " - " as a space, a dash or a colon (WP7.76)."""
    return (r"(?<![\w])" + r"\s*[-\u2013\u2014:,]?\s*".join(re.escape(p) for p in _folded(name).split(" - "))
            + r"(?![\w])")


def _used_words(n: int) -> str:
    return {1: "used once", 2: "used twice"}.get(n, f"used {n} times")


def _exit_note(g: "_Group", short, named=None) -> tuple[str, str]:
    """(words in the "On screen" line, words in "Next to you") for an exit group on the text map. ``named``:
    group -> where it leads, with the part (``parts.exit_dest``, WP7.49)."""
    dest = (named(g) if named is not None else None) or (g.leads_to if g.used and g.leads_to else g.came_from)
    if dest:
        to = f"to {short(dest)}"
        return (f"{to}, {_used_words(g.uses)}" if g.uses else to), to
    if g.tried:
        words = "tried, did not open" if g.kind == K_DOOR else "tried, did not lead anywhere"
    elif g.arrived_from:          # WP7.78: where it leads is not known
        words = f"not used yet, you arrived on it from {short(g.arrived_from)}"
    else:
        words = "not entered yet" if g.kind in (K_DOOR, K_ENTRANCE) else "not used yet"
    return words, words


def _tiles_label(tiles: list[tuple[int, int]]) -> str:
    """"(10..11,5)" for tiles side by side in one row, "(4,6..7)" in one column, else the first tile
    (WP7.42: a sign two tiles wide is listed with both)."""
    xs, ys = sorted({x for x, _ in tiles}), sorted({y for _, y in tiles})
    if len(tiles) > 1 and len(ys) == 1 and xs == list(range(xs[0], xs[-1] + 1)):
        return f"({xs[0]}..{xs[-1]},{ys[0]})"
    if len(tiles) > 1 and len(xs) == 1 and ys == list(range(ys[0], ys[-1] + 1)):
        return f"({xs[0]},{ys[0]}..{ys[-1]})"
    x, y = tiles[0]
    return f"({x},{y})"


def _sign_read(m: MapMemory, t: tuple[int, int]) -> str | None:
    """The text recorded for the sign on tile ``t``: its own, or that of another tile of the same
    sign (the same script; for signs with none, a tile beside it)."""
    if t in m.signs:
        return m.signs[t]
    script = m.sign_tiles.get(t)
    if script:
        return next((text for c, text in sorted(m.signs.items()) if m.sign_tiles.get(c) == script), None)
    if script == 0:
        return next((m.signs[c] for c in ((t[0] - 1, t[1]), (t[0] + 1, t[1]))
                     if c in m.signs and m.sign_tiles.get(c, 0) == 0), None)
    return None


def _folded(text: str) -> str:
    """``text`` in lower case without accents ("Pokémon" is "pokemon")."""
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFKD", text.lower()) if not unicodedata.combining(c))


def _named_in(text: str, maps) -> list[MapMemory]:
    """The places of ``maps`` whose whole label the text writes (case and accents aside), in the order
    the text names them; where a label is part of a longer one named at the same spot ("Pewter City"
    in "Pewter City - Museum 1F"), only the longer. A place's own name after its town ("Museum 1F")
    counts too when it has two words or more and no other place has that name (WP7.42). The " - " of a
    label matches a space, a dash or a colon (WP7.76: Luna's goal naming "Victory Road 1F's north part",
    written inside Victory Road - 1F, was tagged "[in Viridian City]", where (20,16) is a sign)."""
    folded = _folded(text)
    maps = list(maps)
    own: dict[str, list[MapMemory]] = {}
    for m in maps:
        if " - " in m.name:
            own.setdefault(_folded(m.name.split(" - ", 1)[1]), []).append(m)
    found: list[tuple[int, int, MapMemory]] = []       # (start, end, place)
    for m in maps:
        names = [_folded(m.name)]
        mine = _folded(m.name.split(" - ", 1)[1]) if " - " in m.name else ""
        if len(mine.split()) >= 2 and len(own[mine]) == 1:      # "Museum 1F", never "1F" or "Gym"
            names.append(mine)
        for name in names:
            # the " - " between a town and its building may be written as a space, a dash or a colon (WP7.76: "Victory
            # Road 1F" for "Victory Road - 1F")
            for hit in re.finditer(_label_pattern(name), folded):
                found.append((hit.start(), hit.end(), m))
    kept: list[tuple[int, int, MapMemory]] = []
    for start, end, m in sorted(found, key=lambda f: (f[0], -(f[1] - f[0]))):
        if any(s <= start and end <= e for s, e, _ in kept):
            continue                    # inside a longer label named there
        kept.append((start, end, m))
    out: list[MapMemory] = []
    for _, _, m in kept:
        if all(o.key != m.key for o in out):
            out.append(m)
    return out


def _holds(m: MapMemory, tile: tuple[int, int]) -> bool:
    """The memory of ``m`` holds a door, stairs, exit mat, sign, person or thing at ``tile``."""
    e = m.exits.get(tile)
    if e is not None and e.kind != K_EDGE:
        return True
    if tile in m.signs or tile in m.sign_tiles:
        return True
    return any(not p.gone and (p.x, p.y) == tile for p in m.people.values())


def _bearing(dx: int, dy: int) -> str:
    """``north``, ``south-east``... of a step (dx, dy) on the map (y grows southward). A side is
    left out when the other is at least twice as far."""
    ns = "north" if dy < 0 else "south" if dy > 0 else ""
    ew = "west" if dx < 0 else "east" if dx > 0 else ""
    if abs(dy) >= 2 * abs(dx):
        ew = ""
    elif abs(dx) >= 2 * abs(dy):
        ns = ""
    return "-".join(p for p in (ns, ew) if p) or "at"


def _of_you(at: tuple[int, int], t: tuple[int, int], steps: int | None = None) -> str:
    """`` (north-east of you)`` for tile ``t`` seen from ``at``, as the target lines say it (WP7.17,
    WP7.23); empty for the tile the player stands on. With ``steps``, the walk there: when it is long
    by the rule of the explored text (``LONG_WAY_RATIO`` times the straight distance and
    ``LONG_WAY_EXTRA`` steps more), `` (north of you, though only 7 tiles away)`` (WP2.17: in Viridian
    Forest "(18,34), 143 steps from here (north of you)" named a tile 7 tiles away, and the walk went
    the long way round with nothing to say the count was not a slip)."""
    if t == at:
        return ""
    straight = abs(t[0] - at[0]) + abs(t[1] - at[1])
    far = steps is not None and steps >= LONG_WAY_RATIO * straight and steps - straight >= LONG_WAY_EXTRA
    return f" ({_bearing(t[0] - at[0], t[1] - at[1])} of you" + (f", though only {straight} tiles away)" if far else ")")


class WayReader:
    """The planner's walks from where the player stands over the whole current map
    (``pathfind.read_terrain``, ``pathfind.Distances``), for the marks of ``Explorer.text`` and
    ``untried_text``. Reads RAM only. Keeps the map's step graph while the map's tiles stay the
    same (the map, its grid cells and whether the player surfs), and the last search while the
    player, the player's level and everyone's tiles stay the same too: a reading costs about
    0.2 ms when nothing moved, about 1 to 2 ms after a move on a map searched before, and 8 to
    16 ms on the first reading of a map (Viridian City, Viridian Forest).

    The people and things on screen close their tiles, and so, off the screen, do Cut trees, rocks and
    boulders (``Body.fixed``, WP2.17) and, since WP7.38, every object whose movement type never takes
    it off its template tile (``Body.still``: it stands, turns or walks in place, and the game spawns
    it there again): where such an object closes a corridor, the ground past it is no target while it
    is out of sight either. Met on a walk that followed nothing but the line from the turn-2350 save of
    the Gemma 4 12B run of Dec 3, 2026: on Mt. Moon B2F two fossils at (13,7) and (14,7) close the only
    way to the stairs (5,10); from (12,25), off their screen, the line named those stairs, and the walk
    ended at (13,12) "no way on was found from (13,12): what stands at (13,7) is in the way."; then
    ground past them, 3 times in 17 acts. Wanderers stay open: they may have walked off. The walks
    themselves (``walk_to``, ``Executor``) are unchanged: they keep off all such objects where they can
    (``plan_avoiding``), so a step count the line gives now matches the walk where one stood in the
    way (Viridian City's door (36,10) in the Qwen runs of Nov 29: 30 and 44 steps said, 40 and 54
    walked; now 40 and 54)."""

    def __init__(self) -> None:
        self._shape: tuple | None = None
        self._terrain = None
        self._graph: dict = {}
        self._last: tuple | None = None

    def read(self, bridge, profile, key: str, start: tuple[int, int],
             seen: frozenset | None = None, surf: bool = False) -> Distances | None:
        """The walks from ``start`` on map ``key`` (``G.N``), or None when the map in memory is
        not that one (a reading caught between maps). ``seen``: while the place is dark, the tiles seen so
        far (``Explorer.dark_seen``), the only ones a walk may cross (WP7.62). ``surf``: the party can Surf
        (WP7.64): the walks cross water from any shore (``pathfind.with_surf``), as the parts of a place then do, and
        a walk sent there stops at the shore and says how to go on (``Executor._surf_plan``)."""
        t = read_terrain(bridge, profile)
        if t.map_id != _map_id(key):
            return None
        t.seen = seen
        # A Cut tree or a rock off the screen closes its tile as one on the screen does (WP2.17), and so
        # does anyone off the screen whose movement type never takes them off their tile (WP7.38).
        t.bodies = t.bodies + tuple(b for b in read_unloaded(bridge, profile) if b.fixed or b.still)
        if surf:
            t = with_surf(t) or t
        shape =(t.map_id, t.width, t.height, t.surfing, tuple(map(tuple, t.grid.blocks)), seen, surf)
        if shape != self._shape:
            self._shape, self._terrain, self._graph, self._last = shape, t, {}, None
        else:
            self._terrain.bodies = t.bodies
        state = (start, t.player_elevation, t.bodies)
        if self._last is None or self._last[0] != state:
            self._last = (state, Distances(self._terrain, start, t.player_elevation, self._graph))
        self._last[1].strength = strength_on(bridge, profile)       # for a boulder on a way out (WP7.78)
        return self._last[1]


def _map_id(key: str) -> tuple[int, int]:
    g, n = key.split(".")
    return int(g), int(n)


def _and(words: list[str]) -> str:
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def _block_size(m: MapMemory) -> int:
    xs = [x for x, _ in m.seen]
    ys = [y for _, y in m.seen]
    extent = max(max(xs) - min(xs) + 1, max(ys) - min(ys) + 1)
    return max(BLOCK, BLOCK * math.ceil(extent / (BLOCK * MAX_CELLS)))


def _other_names(rest: list[MapMemory], short) -> str:
    """The tail of the "Other places" line for the places past ``MAX_OTHER_MAPS``, already in order (latest
    first): their names alone, ``MAX_OTHER_NAMES`` at most, then how many of them are not named ("; and 23 more:
    Route 1, Pallet Town, ...; the other 3 are not named here"; WP7.93: "..., and 3 more" after "and 23 more" read as
    a second count, Terra T35040). Empty when there are none."""
    if not rest:
        return ""
    names = [o if isinstance(o, str) else short(o.name) for o in rest[:MAX_OTHER_NAMES]]   # names (WP7.43)
    left = len(rest) - len(names)
    tail = f"; the other {left} are not named here" if left > 1 else ("; the other one is not named here" if left else "")
    return f"; and {len(rest)} more: " + ", ".join(names) + tail


def _shortener(here: str):
    """How a place is named in the texts shown from ``here``: by its full label, always (WP7.49). Until
    then names of places inside the same town as ``here`` lost the town's name ("Pallet Town - your house
    1F" was "your house 1F" anywhere in Pallet Town), and Qwen 4 35B's game of Dec 5, 2026 was told "Nothing
    left here. In Pokémon Center 1F (...)" and "Elsewhere: in Pokémon Center 2F" on Route 4 and wrote goals
    about a "Pokémon Center 2F" that every town has. ``here`` is kept for the callers; a name the model sends
    is still matched in its short form too (``_town_shortener``)."""
    return _full_name


def _full_name(name: str) -> str:
    return name


def _town_shortener(here: str):
    """Names of places inside the same town as ``here`` without the town's name, for matching a name the
    model sends in that form (``PlaceGuide.resolve``): ``Pallet Town - your house 1F`` is ``your house 1F``
    anywhere in Pallet Town. The texts name places in full (``_shortener``)."""
    prefix = here.split(" - ", 1)[0] + " - "

    def short(name: str) -> str:
        return name[len(prefix):] if name.startswith(prefix) and len(name) > len(prefix) else name
    return short


def _grid(m: MapMemory, px: int, py: int) -> tuple[int, list[str]]:
    size = _block_size(m)
    seen = {(x // size, y // size) for x, y in m.seen}
    stood = {(x // size, y // size) for x, y in m.stood}
    bx0, bx1 = min(b[0] for b in seen), max(b[0] for b in seen)
    by0, by1 = min(b[1] for b in seen), max(b[1] for b in seen)
    here = (px // size, py // size) if m.inside(px, py) else None
    xl = [f"x{bx * size}" for bx in range(bx0, bx1 + 1)]
    yl = [f"y{by * size}" for by in range(by0, by1 + 1)]
    cell = max(len(s) for s in xl) + 1
    lab = max(len(s) for s in yl)
    lines = [" " * lab + "".join(s.rjust(cell) for s in xl)]
    for by, label in zip(range(by0, by1 + 1), yl):
        row = []
        for bx in range(bx0, bx1 + 1):
            b = (bx, by)
            mark = "@" if b == here else "o" if b in stood else "." if b in seen else "?"
            row.append(mark.rjust(cell))
        lines.append(label.ljust(lab) + "".join(row))
    return size, lines


@dataclass
class _Group:
    kind: str
    direction: str | None
    tiles: list[tuple[int, int]]
    used: bool
    leads_to: str | None
    came_from: str | None
    tried: bool = False
    uses: int = 0
    leads_key: str | None = None
    came_key: str | None = None
    arrived_from: str | None = None
    """``Exit.arrived_from`` (WP7.78): arrived on, and not the way back there."""

    @property
    def untried(self) -> bool:
        """Neither used, arrived through (by a way that leads back) nor tried: what the lists offer as not tried
        yet."""
        return not self.used and not self.came_from and not self.tried

    def label(self, walk: bool = False) -> str:
        """``walk``: a walk_to can be sent to it (the texts with the planner's walks): a mat and side stairs add
        ``WALK_THROUGH``."""
        xs = sorted({t[0] for t in self.tiles})
        ys = sorted({t[1] for t in self.tiles})
        if self.kind == K_EDGE:
            side = SIDE_WORDS[self.direction or "up"]
            if self.direction in ("up", "down"):
                span = f"x={xs[0]}" if len(xs) == 1 else f"x={xs[0]}..{xs[-1]}"
            else:
                span = f"y={ys[0]}" if len(ys) == 1 else f"y={ys[0]}..{ys[-1]}"
            return f"{side} edge at {span}"
        x = str(xs[0]) if len(xs) == 1 else f"{xs[0]}..{xs[-1]}"
        y = str(ys[0]) if len(ys) == 1 else f"{ys[0]}..{ys[-1]}"
        where = f"({x},{y})"
        if self.kind == K_DOOR:
            return f"door {where}"
        if self.kind == K_ENTRANCE:
            return f"{exit_word(self.kind, self.direction)} {where}"
        word = "exit mat" if self.kind == K_MAT else "stairs"
        return f"{word} {where}, press {str(self.direction).upper()}{WALK_THROUGH if walk else ''}"

    def untried_label(self) -> str:
        """The exit as part of a sentence: ``the door at (36,19)``."""
        if self.kind == K_EDGE:
            return "the way on past the " + self.label()
        x = str(self.tiles[0][0])
        y = str(self.tiles[0][1])
        word = exit_word(self.kind, self.direction)
        return f"the {word} at ({x},{y})"

    def status(self, short=lambda name: name, dest=None) -> str:
        """``dest``: group -> the name of where it leads with the part it leads into (``parts.exit_dest``,
        WP7.49), or None for the name the memory recorded."""
        name = (dest(self) if dest is not None else None) or self.leads_to or self.came_from
        if self.used and self.leads_to:
            if self.kind == K_ENTRANCE and self.direction in FALLS:      # WP7.78: one way, down
                times = "" if self.uses < 2 else " twice" if self.uses == 2 else f" {self.uses} times"
                return f"dropped you into {short(name)}{times}"
            return f"leads to {short(name)}"
        if self.came_from:
            return f"you came in here from {short(name)}"
        if self.tried:
            return "tried, did not open" if self.kind == K_DOOR else "tried, did not lead anywhere"
        if self.arrived_from:
            return f"you arrived on it from {short(self.arrived_from)}; not used yet"
        return "not used yet"


def _edge_exit(m: MapMemory, ident: Any) -> bool:
    """The exit whose first tile is ``ident`` (a class-1 target's ident) is a map edge (WP7.25)."""
    e = m.exits.get(tuple(ident)) if isinstance(ident, (tuple, list)) else None
    return e is not None and e.kind == K_EDGE


def _groups(m: MapMemory) -> list[_Group]:
    """Exits of ``m`` with neighbouring tiles of the same kind (in a row or a column) merged,
    in reading order."""
    groups: list[_Group] = []
    done: set[tuple[int, int]] = set()
    for t in sorted(m.exits, key=lambda p: (p[1], p[0])):
        if t in done:
            continue
        e = m.exits[t]
        tiles = [t]
        done.add(t)
        for step in ((1, 0), (0, 1)):
            nxt = (t[0] + step[0], t[1] + step[1])
            while nxt in m.exits and nxt not in done and _same(m.exits[nxt], e):
                tiles.append(nxt)
                done.add(nxt)
                nxt = (nxt[0] + step[0], nxt[1] + step[1])
            if len(tiles) > 1:
                break
        members = [m.exits[p] for p in tiles]
        if e.kind == K_EDGE and m.sealed is not None and not any(x.used or x.came_from for x in members) \
                and m.sealed(t):
            continue                # an edge of ground nobody can get to is no way out (WP7.82)
        groups.append(_Group(
            e.kind, e.direction, tiles,
            used=any(x.used for x in members),
            leads_to=next((x.leads_to for x in members if x.leads_to), None),
            came_from=next((x.came_from for x in members if x.came_from), None),
            tried=any(x.tried for x in members) or _turned_back_below(m, e.kind, tiles),
            uses=sum(x.uses for x in members),
            leads_key=next((x.leads_key for x in members if x.leads_to), None),
            came_key=next((x.came_key for x in members if x.came_from), None),
            arrived_from=next((x.arrived_from for x in members if x.arrived_from), None),
        ))
    return groups


def _turned_back_below(m: MapMemory, kind: str, tiles: list[tuple[int, int]]) -> bool:
    """A door whose tile below (where UP enters it) holds a stop the memory keeps, in force or lapsed
    (WP7.53): the game turned the player back in front of it, so it was tried and did not open. The
    locked Viridian Gym door (36,10) walks the player back from (36,11) before the door is pressed into,
    so ``_bumped`` never marks it; once its stop (met once) lapsed after ``STOP_ACTS``, "the door at
    (36,10) has not been used" came back to the target and the goal menu's candidates (35 of 65 target
    candidates over the hosted menu bench, picked 8 times, from Route 3, Route 4 and Mt. Moon). A stop
    is forgotten when the player stands free on its tile or the story moves on, and so is this."""
    return kind == K_DOOR and any((x, y + 1) in m.stops for x, y in tiles)


def _same(a: Exit, b: Exit) -> bool:
    return a.kind == b.kind and a.direction == b.direction


@dataclass(frozen=True)
class _Sign:
    """A sign not read yet, named in ``untried_text`` like a person (``word`` at x, y)."""
    x: int
    y: int
    word: str = "sign"

    @property
    def the(self) -> str:
        return f"the {self.word}"


def _count(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _sentence(text: str) -> str:
    """``text`` ended with a full stop, unless it ends in a quote that already has one."""
    return text if re.search(r'[.!?…]"$', text) else text + "."


def _met_part(n: int, before: int, times: int, verb: str, one: str, many: str, compact: bool = False) -> str:
    """``n`` people (or things) met in a visit, ``before`` of them talked to (``verb``) before it, in
    ``times`` conversations: "talked to 1 person you had talked to before", "talked to 1 person 3
    times, one you had not talked to before", "talked to 2 people, both talked to before", "talked
    to 3 people (5 times), 1 of them talked to before". ``compact``: "talked to 1 person (met
    before)", "checked 3 things (none met before)"."""
    if compact:
        which = ("met before" if before else "new to you") if n == 1 else \
            f"{'both' if n == 2 else 'all'} met before" if before == n else \
            "none met before" if before == 0 else f"{before} met before"
        return f"{verb} {_count(n, one, many)} ({which})"
    if n == 1:
        had = f"you had {verb} before" if before else f"you had not {verb} before"
        return f"{verb} 1 {one} {times} times, one {had}" if times > 1 else f"{verb} 1 {one} {had}"
    if before == n:
        which = "both" if n == 2 else "all"
    elif before == 0:
        which = "none"
    else:
        which = f"{before} of them"
    return f"{verb} {n} {many}" + (f" ({times} times)" if times > n else "") + f", {which} {verb} before"


def _met_words(v: Visit, compact: bool = False) -> str:
    """What a visit held, after "you" (``_met_part`` for people, then for things), or "talked to
    nobody"."""
    parts = []
    for things, verb, one, many, times in ((False, "talked to", "person", "people", v.talks),
                                            (True, "checked", "thing", "things", v.checks)):
        met = [b for c, b in v.met.values() if (c == "thing") == things]
        if met:
            parts.append(_met_part(len(met), sum(met), times, verb, one, many, compact))
    return (" and " if compact else ", and ").join(parts) if parts else "talked to nobody"


def _last_words(v: Visit, chars: int) -> str:
    """``; the last, BLUE, said "..."`` for the last conversation of a visit that showed a text
    (the speaker's label only when the game printed one, else the word for the person or thing);
    empty when it showed none, or ``chars`` is 0."""
    if v.last is None or not chars:
        return ""
    _, category, word, speaker, quote, *rest = v.last
    if not quote:
        return ""
    name = rest[0] if rest else None            # the trainer's name (WP7.44; absent in a memory saved before)
    who = f"{name} ({word})" if name else speaker or f"the {word}"
    verb = "showed" if category == "thing" else "said"
    return f'; the last, {who}, {verb} "{_sign_text(quote, chars)}"'


def _fold(keys: list[str]) -> list[tuple[list[str], int]]:
    """A list of places with each cycle (of 2 to 4 places) that repeats right after itself folded
    into (cycle, times); the cycle covering the most places wins, earliest first."""
    out: list[tuple[list[str], int]] = []
    i = 0
    while i < len(keys):
        best = None
        for p in range(2, 5):
            unit = keys[i:i + p]
            if len(unit) < p:
                break
            k = 1
            while keys[i + k * p:i + (k + 1) * p] == unit:
                k += 1
            if k >= 2 and (best is None or k * p > best[0] * best[1]):
                best = (k, p)
        if best is None:
            out.append(([keys[i]], 1))
            i += 1
        else:
            k, p = best
            out.append((keys[i:i + p], k))
            i += k * p
    return out


_KIND_NOUNS = {"exit": ("exit", "exits"), "person": ("person", "people"), "thing": ("thing", "things"),
               "sign": ("sign", "signs")}


@dataclass(frozen=True)
class _Past:
    """What lies past a stop in force in a place the player is not in (``Explorer._past_stops``): the
    tiles reached only past one, and the other tiles reached (WP7.19). With ``reach`` (``Explorer._reach_of``:
    the tiles the planner reached there on the latest visit, WP7.50) also what no such walk reached: the
    texts of other places leave both out."""
    behind: set[tuple[int, int]]
    free: set[tuple[int, int]]
    reach: set[tuple[int, int]] | None = None
    counters: frozenset[tuple[int, int]] | None = None
    """The place's counter tiles (``Explorer._counters``), or None when not known."""

    def _past(self, spots, more=()) -> bool:
        spots = list(spots)
        if self.reach is not None and not any(t in self.reach for t in (*spots, *more)):
            return True             # no walk of the latest visit came there (WP7.50)
        if not self.behind:
            return False
        return any(t in self.behind for t in spots) and not any(t in self.free for t in spots)

    def tile(self, t: tuple[int, int], across: bool = True) -> bool:
        """A person, thing or sign at ``t``: every tile beside it the planner reached is past a stop
        (its own tile does not count: a person far off the screen is no body to the planner), or no tile
        beside it was reached. ``across``: for the second test a tile two away in a straight line counts as
        beside it too when a counter lies between (the planner talks to someone across a counter,
        ``pathfind._goals``; a sign is read only from beside it). With ``counters`` not known, any such
        tile counts, as before WP7.67: then Route 25's item ball (26,2), behind a small tree, was "1 thing not
        checked" because (24,2), two to its west with no counter between, was reached (QWEN T9219)."""
        spots = [(t[0] + dx, t[1] + dy) for dx, dy in DIRECTIONS.values()]
        more = [(t[0] + 2 * dx, t[1] + 2 * dy) for dx, dy in DIRECTIONS.values()
                if self.counters is None or (t[0] + dx, t[1] + dy) in self.counters] if across else []
        return self._past(spots, more)

    def exit(self, g: "_Group") -> bool:
        """Exit ``g``: every tile it is used from that the planner reached is past a stop, or none was
        reached."""
        spots = []
        for x, y in g.tiles:
            if g.kind == K_DOOR:
                spots.append((x, y + 1))
            elif g.kind == K_ENTRANCE:
                spots += [(x + dx, y + dy) for dx, dy in DIRECTIONS.values()]
            else:
                spots.append((x, y))
        return self._past(spots)

    def side(self, m: "MapMemory", side: str) -> bool:
        """Side ``side`` of ``m``: no tile reached there shows its end on screen (``_sides_in_view``)."""
        return self.reach is not None and side not in _sides_in_view(m, self.reach)


def _gone_over(m: MapMemory) -> set[str]:
    """The sides of ``m`` whose edge the player crossed: how far the place goes there is known, though no screen may
    have stopped at it (a slope ridden up over the edge, WP7.78, item 55)."""
    return {e.direction for e in m.exits.values() if e.kind == K_EDGE and (e.used or e.came_from)}


def _left_to_try(m: MapMemory, past: "_Past | None" = None, inside=None, not_sides=(), checked=()) -> list[str]:
    """What another place still has that is not tried, in a few words each ("1 person not talked
    to", "the north and south not seen"); empty when nothing is left. ``past``: what lies past a stop
    in force there is left out (WP7.19). ``inside``: one part of a place of several (``parts.inside``,
    WP7.43): only what is in it, and nothing of the sides (they are the map's). ``not_sides``: sides there is nothing to
    say of (``Explorer.unseeable``, ``_gone_over``; WP7.78). ``checked``: ``Explorer._checked_kinds`` (WP7.80)."""
    past = past or _Past(set(), set())
    keep = inside or (lambda kind, tile: True)
    out = []
    exits = sum(1 for g in _groups(m) if g.untried and not past.exit(g) and keep(g.kind, g.tiles[0]))
    if exits:
        out.append(_count(exits, "exit", "exits") + " not tried")
    waiting = [p for p in m.people.values() if not p.gone and p.waiting and not past.tile((p.x, p.y))
               and keep(None, (p.x, p.y)) and not (p.category == "thing" and p.word in checked)]
    people = sum(1 for p in waiting if p.category != "thing")
    if people:
        out.append(_count(people, "person", "people") + " not talked to")
    things = len(waiting) - people
    if things:
        out.append(_count(things, "thing", "things") + " not checked")
    unread = [t for t in m.unread_signs() if not past.tile(t, across=False) and keep(None, t)]
    if len(unread) == 1:            # WP7.74: with its tile (Terra T10950: "1 sign not read" sent no one to it)
        out.append(f"the sign at ({unread[0][0]},{unread[0][1]}) not read")
    elif unread:
        out.append(_count(len(unread), "sign", "signs") + " not read")
    unseen = [SIDE_WORDS[s] for s in SIDES if s not in m.edges and s not in not_sides and not past.side(m, s)]
    if unseen and inside is None:
        out.append(f"the {_and(unseen)} not seen")
    return out


def _straight(tiles, x: int, y: int) -> int:
    return min(abs(t[0] - x) + abs(t[1] - y) for t in tiles)


def _group_way(g: _Group, ways: Distances) -> Way | None:
    """The shortest of the planner's walks to the tiles of an exit group (onto an edge tile,
    through a door, stairs or mat). For an edge only a walk that stands on the edge tile counts
    (one with someone standing there would stop beside it, which crosses nothing)."""
    if g.kind == K_EDGE:
        return ways.edge_way(g.tiles, g.direction)          # WP7.84: a tile with ground past it first
    found = [w for w in (ways.way(t) for t in g.tiles) if w is not None]
    return min(found, key=lambda w: w.steps) if found else None


def _exit_closed(g: "_Group", ways: Distances) -> bool:
    """A door, stairs, entrance or mat of the current map whose every tile is blocked ground now (WP7.74): the Pokémon
    League's doors, closed again after a loss (pret: their ``OnLoad`` opens a door only while ``FLAG_DEFEATED_*`` is
    set, and a white-out clears those flags). The exits list had given the closed door (6,2) "6 steps from here to
    (6,3)", and go_to blamed the trainer standing on the straight line (Terra T8755, T9032, T9114, T9359, T9880)."""
    from harness.gen3.tilemap import BLOCKED
    if g.kind == K_EDGE or not g.tiles:
        return False
    t = ways.terrain
    try:
        # at the tile's own level (a door at level 0 is no warp; Seafoam's stairs are blocked from level 4)
        return all(t.tile(x, y, _own_level(t, x, y, ways.elevation))[0] == BLOCKED for x, y in g.tiles)
    except Exception:  # noqa: BLE001 - a made-up terrain
        return False


def _own_level(t, x: int, y: int, fallback: int) -> int:
    """The level a tile is entered at: its own elevation, or ``fallback`` where it has none (0 or 15)."""
    level = t.elevation(x, y)
    return fallback if level in (0, 15) else level


def _walked(way: Way) -> int:
    """Steps of a walk to an exit, as the feedback counts them (WP7.11): to the tile it is used
    from, without the press through a door, stairs or exit mat (``Way.press``)."""
    return way.steps - (1 if way.press is not None else 0)


def _steps_words(n: int) -> str:
    return "1 step" if n == 1 else f"{n} steps"


_USE_WORDS = {K_DOOR: "walk {} into it", K_ENTRANCE: "step {} onto it", K_EDGE: "{} crosses it"}


def _exit_mark(g: _Group, way: Way | None, at: tuple[int, int] | None = None) -> str:
    """The mark of one exit of the current map (WP7.11: every exit, whatever its length): how far
    the tile it is used from is, and for an exit not used yet, the press that uses it. "no way found
    from here" when there is none. A mat or side stairs is used by standing on it (its line says the
    press); an edge by standing on its nearest reachable tile and pressing on. ``at``: the player's
    tile, to say which way that tile lies (the target line, WP7.23)."""
    if way is None:
        return "no way found from here"
    n, (x, y) = _walked(way), way.stand
    if n:
        text = f"{_steps_words(n)} from here to ({x},{y}){_of_you(at, (x, y), n) if at is not None else ''}"
    else:
        text = "you stand on it" if g.kind in (K_MAT, K_STAIRS) else f"you stand at ({x},{y})"
    if g.untried and g.kind in _USE_WORDS:
        press = way.press if g.kind != K_EDGE else g.direction
        text += ", then " + _USE_WORDS[g.kind].format(str(press).upper())
    elif g.kind == K_EDGE and not n:     # used before: standing on it, the press is said too (WP8.59)
        text += f": {str(g.direction).upper()} crosses it"
    return text


def _untried_exit_note(way: Way) -> str:
    """`` (N steps from here)`` after an exit named in ``untried_text`` (every one, as in the
    explored text: WP7.11)."""
    n = _walked(way)
    return f" ({_steps_words(n)} from here)" if n else " (where you stand)"


def _is_long(way: Way, straight: int) -> bool:
    return way.steps >= LONG_WAY_RATIO * straight and way.steps - straight >= LONG_WAY_EXTRA


def _long_note(way: Way, straight: int, form: str) -> str:
    return form.format(way.steps) if _is_long(way, straight) else ""


def _way_mark(way: Way | None, straight: int) -> str | None:
    """What the line of a person or thing says of the planner's way to it: nothing for an
    ordinary way, its length for a long one, and that there is none. (Exits: ``_exit_mark``.)"""
    if way is None:
        return "no way found from here"
    return f"{way.steps} steps from here" if _is_long(way, straight) else None


def _stands_on(m: MapMemory, g: _Group, ways) -> str:
    """``the boulder stands on it now (Strength is in use: standing at (12,20), LEFT pushes it); `` for an exit of one
    tile with a thing the memory last saw standing on it, else "" (WP7.78, item 74: a boulder pushed onto Victory
    Road 1F's exit mat (11,20) was named by no text, Luna T47012 to T47100)."""
    if len(g.tiles) != 1:
        return ""
    tile = tuple(g.tiles[0])
    p = next((p for _, p in sorted(m.people.items()) if (p.x, p.y) == tile and not p.gone and p.category == "thing"), None)
    if p is None:
        return ""
    push = None
    if getattr(ways, "strength", False):
        from harness.gen3.actions import _push_clause
        from harness.gen3.pathfind import _people_in_way
        why = _people_in_way(ways.terrain, ways.start, ways.elevation, tile)
        push = _push_clause(next(((at, d) for t, at, d in why.pushes if t == tile), None), ways.start) if why else None
    return f"{p.the} stands on it now" + (f" ({push})" if push else "") + "; "


def _exit_lines(m: MapMemory, px: int, py: int, short, sw: "_StopWays | None" = None,
                say: "_StopSay | None" = None, where=None, dest=None, undone=None) -> list[str]:
    """``where``: for a place of several parts, group -> ``, in the west part`` (WP7.43); ``dest``: group ->
    where it leads, with the part (``parts.exit_dest``, WP7.49); ``undone``: map key -> what leaving for it has undone
    (``LeaveRecord.exit_words``, WP7.77), said on the first line of an exit leading there."""
    groups = _groups(m)
    if not groups:
        return ["Exits seen here: none yet."]
    shown = groups
    if len(groups) > MAX_EXITS:
        near = sorted(groups, key=lambda g: _straight(g.tiles, px, py))[:MAX_EXITS]
        shown = [g for g in groups if g in near]
    lines = ["Exits seen here:"]
    told: set[str] = set()
    for g in shown:
        line = f"- {g.label()}{where(g) if where is not None else ''}: {g.status(short, dest)}"
        if g.uses >= TIMES_SHOWN_FROM and (g.used or g.came_from) and g.direction not in FALLS:      # not a way only arrived on (WP7.78)
            line += f", used {g.uses} times"
        if sw is not None:
            if _exit_closed(g, sw.ways):
                line += "; blocked now, so it cannot be used as it is"     # WP7.74
                lines.append(line)
                continue
            way, stop = sw.find(lambda d: _group_way(g, d))
            if way is not None and _walked(way):
                line = line.replace(g.label(), g.label(walk=True), 1)     # WP7.79
            on = _stands_on(m, g, sw.ways) if way is None and stop is None else ""          # WP7.78
            line += "; " + on + (say(stop) if stop is not None else _exit_mark(g, way))
        to = g.leads_key if g.used and g.leads_to else g.came_key
        if undone is not None and to is not None and to not in told:
            told.add(to)
            words = undone(to)
            if words:
                line += f"; {words}"
        lines.append(line)
    if len(groups) > len(shown):
        lines.append(f"- and {len(groups) - len(shown)} more further away")
    return lines


def _people_lines(m: MapMemory, px: int, py: int, sw: "_StopWays | None" = None,
                  say: "_StopSay | None" = None, now: int | None = None) -> list[str]:
    """``now``: the act clock, for a tree cut before that stands again (``cleared_words``, WP7.66)."""
    lids = {id(p): lid for lid, p in m.people.items()}
    people = sorted((p for p in m.people.values() if not p.gone),
                    key=lambda p: (abs(p.x - px) + abs(p.y - py), p.y, p.x))
    if not people:
        return []
    shown = people[:MAX_PEOPLE]
    head = "People seen here" if all(p.category != "thing" for p in shown) else "People and things seen here"
    labels = []
    quoted: set[tuple[str | None, str]] = set()
    for p in shown:
        label = p.label(again=(p.speaker, p.quote) in quoted)
        if p.quote:
            quoted.add((p.speaker, p.quote))
        if sw is not None and p.waiting:
            way, stop = sw.find(lambda d: d.way((p.x, p.y)))
            mark = say(stop) if stop is not None else _way_mark(way, abs(p.x - px) + abs(p.y - py))
            if mark:
                label += f", {mark}"
        again = cleared_words(m, lids[id(p)], now) if now is not None else None
        if again:
            label += f", {again}"
        labels.append(label)
    text = f"{head} (where last seen), nearest first: " + "; ".join(labels)
    if len(people) > len(shown):
        text += f"; and {len(people) - len(shown)} more further away"
    return [text + "."]


CLEARED_VERBS = {"small tree": "cut", "cracked rock": "smashed"}
"""Things a field move takes away for the time the player stays (``MapMemory.cleared``, WP7.66), with the verb."""


def cleared_words(m: MapMemory, lid: int, now: int) -> str | None:
    """``you cut it 81 turns ago, and it stands again`` for a thing of ``m`` seen cut (or smashed) at an earlier
    act that stands now (``MapMemory.cleared``; not gone), else None (WP7.66: in the Luna game the small tree
    (19,24) in Vermilion City, cut at T5357, stood again from T5438 and was named only as "checked")."""
    p = m.people.get(lid)
    act = m.cleared.get(lid)
    if p is None or act is None or p.gone or p.word not in CLEARED_VERBS:
        return None
    n = now - act
    ago = "1 turn ago" if n == 1 else f"{n} turns ago" if n > 1 else "earlier"
    return f"you {CLEARED_VERBS[p.word]} it {ago}, and it stands again"


def _sign_lines(m: MapMemory, px: int, py: int) -> list[str]:
    if not m.signs:
        return []
    signs = sorted(m.signs.items(), key=lambda kv: (abs(kv[0][0] - px) + abs(kv[0][1] - py), kv[0][1], kv[0][0]))
    shown = [f'{_tiles_label(m.sign_group(t))} "{text}"' for t, text in signs[:MAX_SIGNS]]
    more = f"; and {len(signs) - MAX_SIGNS} more further away" if len(signs) > MAX_SIGNS else ""
    return ["Signs read here, nearest first: " + "; ".join(shown) + more + "."]


def _unread_sign_lines(m: MapMemory, px: int, py: int, sw: "_StopWays | None" = None,
                       say: "_StopSay | None" = None) -> list[str]:
    """The signs of this place seen and not read, with their tiles (item 117): another place's line counts them ("in
    Pewter City (through 19 exits): 2 signs not read"), and in the town nothing named them once they were off the
    screen, so Terra went there three times, looked along the edges and left with "no unread signs listed" (T27531)."""
    unread = sorted(m.unread_signs(), key=lambda t: (abs(t[0] - px) + abs(t[1] - py), t[1], t[0]))
    if not unread:
        return []
    shown = []
    for t in unread[:MAX_SIGNS]:
        label = _tiles_label(m.sign_group(t))
        if sw is not None:
            way, stop = sw.find(lambda d: d.way(t))  # noqa: B023 (called at once)
            mark = say(stop) if stop is not None else _way_mark(way, abs(t[0] - px) + abs(t[1] - py))
            if mark:
                label += f", {mark}"
        shown.append(label)
    more = f"; and {len(unread) - MAX_SIGNS} more further away" if len(unread) > MAX_SIGNS else ""
    return ["Signs seen here and not read yet, nearest first: " + "; ".join(shown) + more + "."]


# --- novelty ------------------------------------------------------------------------

def _digest(text: str) -> str:
    return hashlib.blake2b(text.encode("utf-8", "surrogatepass"), digest_size=6).hexdigest()


NOVELTY_PROGRESS = ("map:", "party:", "milestone:", "flags:", "vars:")
"""The progress tokens that are novelty too (see the module docstring for those left out)."""
_NUMBER = re.compile(r"\d+")


def novelty_tokens(facts, tm: TileMap | None, size: tuple[int, int] | None) -> set[str]:
    """Opaque tokens describing what this reading shows; see the module docstring."""
    if facts.mode == "battle":
        battle = facts.battle
        if battle is None:
            return set()
        return {f"foe:{b.species_id}" for b in battle.battlers if b.side == "opponent" and b.species_id}
    s = facts.snapshot
    key = f"{s.map_group}.{s.map_num}"
    tokens = {t for t in facts.progress if t.startswith(NOVELTY_PROGRESS)}
    tokens.add(f"map:{key}")
    if facts.progress:          # empty on a lag frame, when the bag may be half-written
        tokens.update(f"item:{it.item_id}" for pocket in s.bag.values() for it in pocket)
        tokens.add(f"owned:{s.dex_owned}")      # a species newly owned (WP8.59)
    n = NOVELTY_BLOCK
    if facts.mode == "overworld":
        tokens.add(f"stood:{key}:{s.x // n},{s.y // n}")
    ms = facts.mode_state
    if ms.text is not None and not ms.text_printing:
        tokens.add("text:" + _digest(_NUMBER.sub("#", ms.text)))
    return tokens
