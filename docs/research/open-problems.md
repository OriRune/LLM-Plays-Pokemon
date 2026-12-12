# Open problems

What still stops models, the evidence, and ideas not built. Some of this is the game being hard rather than the harness being wrong; log audits ([how-to-measure.md](how-to-measure.md)) are how we tell the two apart.

## 1. Stale and false beliefs from the model's own notes

- A stall map of the long local Qwen 4 game put 76% of its turns in stalls; the largest cause was false route or dead-end beliefs, 2,705 of 5,135 stall turns (WP8.38, night notes Dec 6). It held "the Cerulean exit is at the top of B2F" and "Route 4 east needs Cut", and took about 3,600 turns and a tip to cross Mt. Moon (WP7.49, WP7.50).
- gpt-6.1-terra searched about 950 turns for a person it had already rescued: its own place notes still said where she had gone, and the rescue had dropped out of the 6 recent events shown (Terra audit 8, night notes Dec 12).
- Gemma 4 12B held each main goal a median of 72 turns; 73% of its goal-turns were under goals 100 or more turns old (Goals review, Dec 4).

`claim_check` shows evidence under negative claims ("blocked", "no exit") but catches no positive false belief, and descriptive text did not change actions in the probes (WP8.38, WP6.6 to WP6.8). **Not built:** counter-evidence for notes about people; expiry of old entries by default (`prompt.claim_expiry_turns` exists, off); checking positive route claims against the exploration memory.

## 2. Puzzles that reset

Entering Route 23 resets every Victory Road floor switch (the game's `Route23_OnTransition` sets their vars to 0); leaving a floor, a white-out or a wild battle can also put boulders back (Terra audits 3 and 6, night notes Dec 11).
- gpt-6-luna has been in Victory Road from about turn 21,800 to past 37,600, solving the first floor many times and losing it each time it left (night notes Dec 10 to 12; run log).
- gpt-6.1-terra spent about 1,400 turns there, then solved it.

The harness says what changed ("Since you were last here, (12,14..15) are blocked now.", WP7.65) but not why, and says nothing when a boulder goes back after a battle. The target line kept naming far places ("Nothing left here. In Route 21 - North ..."), and Luna followed it out of the cave at least once (night notes, Dec 11). **Not built:** a note that leaving to Route 23 reset the switches; "the boulder is back at its start"; switch-gated barriers in the map parts; water currents in Seafoam (the planner sent a player over fast current with "press A to Surf", night notes Dec 12).

## 3. Teams carried by one Pokémon, and long battles

- Strong models solo with their starter: team-test base arms gave other members 0 to 1.8% of the experience. gpt-6.1-terra, with Lapras raised by Rare Candy to Lv 62 beside Venusaur at 66, fought 79 battles with Venusaur and 1 with Lapras in about 350 turns: "soloing is a habit, not a level-gap judgement" (team-diversity notes, Dec 12).
- That habit blocks the end game. Terra reached the Champion with Venusaur at Lv 80 to 99 and the rest far behind and lost again and again (turns 8,742, 9,087, 13,722, 13,859 and later); one battle against Agatha's Gengar ran 165 turns with no stuck signal, since battle turns do not count toward stall detection (Terra audits 7 and 8). Luna whited out more than once when its lone Venusaur fainted (night notes, Dec 11).
- Only a pinned goal with a clear level target moved experience to a teammate ([what-helped.md](what-helped.md)).

**Not built:** a stall signal inside very long battles; team help that is not game knowledge.

## 4. Route planning across maps

- `go_to` follows only exits the player walked through; ferry and Fly hops are not edges, so after 5 or more ferry rides Terra was still told "go_to only follows ways you have already used" (15 refusals, Terra audit 8).
- An exit keeps its first destination: the Vermilion dock still "leads to S.S. Anne - Exterior" after the ship left, misleading Terra for about 110 turns (Terra audit 7).
- The target's "Nothing left here. In <far place>" form, shown while the current place still had an unread sign or an unsolved puzzle, appeared on 114 to 269 prompts in each audited stretch and was copied into goals (Terra audits 3, 4 and 6).

**Not built:** ferry and Fly edges; ranking the target against link rooms and far places (left open, WP7.56).

## 5. Memory caps

The knowledge base holds 200 entries by default. Qwen 4 reached it and had 48 turn writes and 160 reflection writes refused (night notes, Dec 6). gpt-6.1-terra had cap refusals in 26 of 29 reflections of one stretch, among them which Pokémon can learn which TM, which it then re-checked by hand for about 25 turns; another such write was refused as "repeats what you are shown every turn" though it was shown only on a passing screen (Terra audit 9). It never deleted an entry on its own (Terra audit 4). **Not built:** eviction of old entries; a long-term memory with lookup.

## 6. Small models and goal fixation

The 12B, E4B, 26B and the 9B models mostly stall in the first hour on a goal they hold against the evidence ([models.md](models.md)). Of 361 reflections the 12B ran after a stall notice or escalation, 42 changed its goals; when they did, new ground in the next 20 turns rose from 8% to 17% (n = 32) (Goals review, Dec 4). The rule that takes a goal off when it is sent in both `goals` and `done` twice cost the 12B its main goal in all three seeds of one bench (night notes, Dec 6); the rule was kept. The one format the 12B reliably used was a closed question (menu choices, the ladder's "worded" question).

## 7. Screens not read yet

PC box screens, the Hall of Fame and credits, Oak's rating, the mailbox, the Move Maniac's lists, ferry rides, and the learn-move question inside evolution (handoff_2026-12-08.md, night notes Dec 12). Running Shoes are unused: the harness cannot hold B while walking.

## Ideas discussed, not built

- A rationale trial: a strong model explains its chosen action from the prompt alone, as training data (handoff_2026-12-08.md).
- Goals the harness proposes at a stall, from texts the prompt already holds, as a closed choice; flagged as a decision for the project owner, since the harness would then suggest goals (Goals review, Dec 4).
