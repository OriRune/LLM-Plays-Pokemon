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

## The hard-problems review (Dec 12, 2026)

Two independent readers (Claude Fable and gpt-6.3-astra) went over five long games (about 95,000 turns: Luna to T40,300, both Terra games, Sol, Qwen 4), the night notes, nine Terra audits and 270 coach records, and ranked what still costs the most play. Several sharpen the sections above; the rest are new. P1, P2, P3, P4 and P9 went to a solving round the same day (Fable and Astra independently, then cross-critique).

- **P1. A solved puzzle is never kept** (sharpens §2). Luna opened Victory Road 1F 22 to 25 times from T22,574 and never reached Indigo Plateau; on Dec 12 it opened the barrier at T40,156, reached 2F at T40,168, went straight back down, left to Route 23 at T40,231 and found the barrier closed at T40,232. Without a coach hint its first push went the wrong way 204 times in 258, with one the right way 157 in 170: a procedure it had performed is not kept. About 26,600 turns across the games were spent in Victory Road.
- **P2. The progress signals are geographic and pull the model away** (sharpens §4). "Nothing left here. In <far place>" was on 765 of Luna's 1,044 Victory Road prompts after WP7.74; 62 of 81 goal-menu changes to Route 21 or 23 inside Victory Road were followed by leaving the cave within 20 turns. The stall detector is silent in 100- to 187-turn battles and fired 19 area notices during a productive grind.
- **P3. Campaign planning: team, moves and resources** (sharpens §3). Models overwrite the lead's attacks with HMs and treat 0 PP as permanent ("Frenzy Plant has no PP left, so I'll replace it with Cut", Terra game 2 T11,465); Luna's Venusaur has had Strength, Sleep Powder, Leech Seed and Cut since T18,947 and was paralysed for 1,862 turns. Terra game 2 won the League after 24 League white-outs, when Venusaur reached Lv 100.
- **P4. Fixation in three forms** (sharpens §6). Small models hold one goal for hundreds of turns; strong models keep the right goal and repeat a failing method (Luna: dark Rock Tunnel 5,794 turns, Sol about 150; Terra game 1 asked for the same unreachable tile 62 times, none in a row); capable models reword goals often and keep the same false theory (Qwen 4: 195 first-goal wordings, 504 replies about Cut).
- **P5. Memory is monotone, the game is not** (sharpens §1 and §5). The exploration memory states what was once true after the game reverted it (switches, Cut trees, ships, League doors); "What you know that matches now" ranks by word overlap and after a reset shows old boulder tiles and failed attempts over the solution (about 115 of 517 coach harness notes); finished errands come back when the completion write is refused at the cap (Lostelle, 952 turns; Fuji searched for after the rescue by Qwen and Luna).
- **P6. The encounter tax** (new). RUN turns: Terra game 1 3,325 (20%), Luna 4,027 (10%), Terra game 2 1,743 (11%); about 10,000 walks cut by a battle; a Repel chosen 0 times in Luna's 40,885 turns and 7 times in all, with money past 180,000. Telling the model about Repels would be game knowledge.
- **P7. Instructions that outlive their truth** (new). Coach pins sent players back 160 to 670 turns five times; Luna on 2F was still shown the finished barrier pin; the Meteorite request stayed 518 turns after delivery. "Done" is not machine-checkable for free text.
- **P8. True information does not change behaviour** (new as one problem). Target lines are followed 3 to 34% of the time; a tip shown on 300 of 300 turns was acted on 0 times; recaps were quoted then ignored. What did move actions: a goal at a battle's start, the model's own failure tally, a tile with a step count, truth fixes.
- **P9. No cheap, valid test for late-game fixes** (new). The costliest problems are 1,000- to 18,000-turn events in single games; bench starts last at most about 250 turns, hosted Codex models have no seed, and seed noise exceeds arm differences.
- **P10. Actions lost at stops** (new). 10 to 17% of turns lose actions to a stop ("The place changed after the walk_to", "A battle started"), each costing a model call; continuing blind would act on a state the model never saw.
- **P11. Fast travel unused** (adds to §4). Fly chosen: Sol 138, Terra game 2 40, Luna 22, Terra game 1 0, Qwen 0.

Faults found on the way, for the fix list: an escape and a new wild battle in one act told as "Foe Geodude left the battle and foe Onix came out" (about 1,000 turns of Terra game 1); goals naming "Victory Road 1F" tagged as Viridian City (824 of Luna's prompts); the ray line saying "blocked" past a pushable boulder; "pushing it cannot clear it" said of pushes that then cleared it; a floor switch called "open ground" in goal notes; the stuck fingerprint ignoring boulder positions.

## Ideas discussed, not built

- A rationale trial: a strong model explains its chosen action from the prompt alone, as training data (handoff_2026-12-08.md).
- Goals the harness proposes at a stall, from texts the prompt already holds, as a closed choice; flagged as a decision for the project owner, since the harness would then suggest goals (Goals review, Dec 4).
