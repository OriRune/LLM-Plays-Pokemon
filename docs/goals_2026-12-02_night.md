# Goals for Dec 1, 20:15 to about Dec 2, 20:30

The short sheet to re-read at every wake-up and after every context compaction. The user agreed to
this queue on Dec 1 (evening); the machine is free for at least 24 hours.

## The questions

1. Do the closed questions about a stalled goal (`goal_ladder`, WP8.18, branch `ladder`) help the
   12B? Compared with the same config without them (`bench_12b_choice_notypes.toml`).
2. Do the Dec 1 changes behave with a real model: chained chooses (WP7.32), "done twice", the
   corner fix (WP7.31)?
3. What happens further into the game? (The user's idea: let the most promising game keep going.)

## The queue, in order (one local model server; 12B at about 15 s a turn)

- [x] 1. E2 and E4, ladder on and off, 3 seeds, interleaved by seed. Running from
      `.claude/worktrees/run2` (detached at `3f05a02`), log `ladder_bench.log` in the scratchpad,
      background task `bhntlunyv`. At most 6.5 h (to about 02:45).
- [x] 2. B3 and B5, 10 seeds, on the new code: are chains sent and completed? Needs a new config
      file (a copy: the bench skips by file digest). About 0.5 h.
- [x] 3. E7 (the Oak-house belief, turn-250 save of the Dec 1 game; on branch `ladder` at
      `a672e48`), ladder on and off, 3 seeds. At most 4 h.
- [ ] 4. Whole games from the bedroom, 300 turns, ladder on and off, 2 seeds. About 5 h.
- [ ] 5. The long game, with whatever time is left (about 8 h, about 1,900 turns): the 12B chain
      `runs/20261129-231317_*` (turn 500, Viridian City, parcel in the bag) resumed on the current
      code; the ladder on only if 1 and 3 showed no harm. Numbered checkpoints every 50 turns and
      at milestones, with memory: each can start a bench test later. If 400 turns bring no
      milestone, stop it and resume a further save with the 12B instead (the hosted Haiku game
      past the Boulder Badge, with that game's memory), to see the later game.

## Rules for this night

- **If the questions make it worse in 1, stop and fix before 3 and 4** (agreed with the user).
  Then 2 and 5 go first.
- Every run is audited (reading agents; no GPU). Every "harness wrong" claim is verified first.
- Never edit, check out or merge in a worktree a live run was started from (`run2` now). A new
  step that needs newer code starts from another free worktree (`run1`, `run3` to `run5`)
  detached at the commit wanted.
- The full suite runs only in a gap between steps; merging `ladder` to main waits for one.
- Reserve: if something looks promising on 3 seeds, more seeds on it come before step 5.
- All the standing limits hold (no other cloud service, key never printed, push only `main`,
  noreply address, ROM untouched, nothing written into run folders, nothing deleted; root drive
  15 GB free at 20:27, a 300-turn game takes 11 MB).

## Building that needs no GPU (agents, in worktrees)

- The restricted `explore` action: own opt-in switch, offered only on a stall-notice turn and the
  two after, used up by one walk.
- The design for goals with a harness-checked condition, for the user's review.

## Still to do when the ladder's verdict is in

AGENTS.md and spec text for WP8.18 (the agent's text is in its report), merge `ladder`, push.

## Log

- 02:15. Step 1 done: E2 0/3 with the ladder against 1/3, E4 2/3 against 2/3. No gain; two faults read
  in the logs ("not real?" answered yes 7 of 7 and the goals then refused; a parked goal brought back by
  an unrelated Potion). Stopped and fixed, as agreed: `prompt.ladder_unreal` off by default; a blocked
  goal waits while its block holds.
- 02:32. Step 2 done: B3 10/10, B5 10/10, turns as before; the 12B sends bag picks one a turn.
- The explore action (WP7.33) came back from its agent, was reviewed and merged with the ladder.
  Full suite on the merged code: 3,341 passed, 7 skipped. Merged to `main`.
- 02:45. Step 3 started from `run2` (detached at `c4448d9`): E7, three arms (`bench_12b_chain`,
  `bench_12b_ladder2`, `bench_12b_explore`), 3 seeds, interleaved; log `e7_bench.log`, task
  `bs9kn0blc`; at most 5.6 h. Then step 4 (decide its arms from step 3), then step 5.
- 03:15. The three audits of step 1 (1,500 turns) came back; six faults verified in the records and
  fixed by an agent (WP7.34, branch `fix34`), full suite 3,353 passed after two expectation updates.
- 08:35. Step 3 done: E7 base 0/3, fixed ladder 2/3, explore 1/3. Promising for the ladder, so by the
  reserve rule: seeds 4 to 6 of E7, base against `bench_12b_ladder2`, from `run2` (still `c4448d9`),
  started 08:46, log `e7_bench2.log`, task `b8m2i2u6l`, at most 3.75 h.
- Change of plan, 08:40: step 4 (whole-game pairs) is deferred; after the E7 seeds the long game
  takes the rest. The long game starts from `states/bench/e1_parcel.state` (the 12B's own game at
  turn 310, just after the clerk's scene, with the event record) on `main` with WP7.34, with the
  ladder's help, `asked_line`, `event_log`, `goal_check` and `goal_ladder`; checkpoints every 50
  turns. Fallback after 400 turns with no milestone: the Haiku game's save past the Boulder Badge.
- 12:52. E7 seeds 4 to 6 done. Six seeds a side: base 0/6, fixed ladder 2/6 (p about 0.45). Turns on
  Route 1: base 0, 0, 0, 6, 2, 0; ladder 26, 38, 21, 32, 31, 63. The four ladder failures all stalled
  at rows 25 to 28 of Route 1. Audits of the nine step 3 trials read and verified; one fault fixed (a
  waiting goal listed and sent in `done`).
- 13:03. Full suite on `main` (`5d05525`): 3,354 passed, 7 skipped. Step 5 started from `run3`
  (detached at `5d05525`): `configs/long_12b.toml --resume states/bench/e1_parcel.state --budget 1600`,
  log `long_game.log`, task `bhaeqlqqn`; about 7 h. Check at about 400 turns: no milestone means stop
  it (`python -m harness operator RUN_DIR quit`) and resume the Haiku save past the Boulder Badge.
- 18:09. The long game was stopped with a save at turn 1319 (`runs/20261202-130225_*`,
  `manual_001319.state`, 21 checkpoints): 1,006 turns, no milestone, all in Viridian City and Route 22.
  The 400-turn check was missed: nothing woke the session during the quiet run. Read in its record: the
  ladder parked the right goal ("Deliver Oak's Parcel to Professor Oak") at 348 as blocked by the old
  man's "I absolutely forbid you", parked "Find Professor Oak's Lab in Pallet Town" at 671 as blocked
  by the lab door used 37 times, and made the parcel goal wait three more times at `ladder_limit`.
  The ladder is not for whole games as it is.
- 18:10. Fallback started from `run3` (detached at main): `configs/long_12b_later.toml` (no ladder)
  resumed from the Haiku game's `milestone_boulder_badge.state` (turn 454, Pewter Gym, Wartortle
  Lv 17), budget 400, log `later_game.log`, task `bd5l43bpu`. The user (18:20): it may keep going past
  the planned time until they ask for the GPU back; resume it with a larger budget when it ends.
  A recurring timed check runs every 2 hours at :17 (cron job 3981cf08, session only).
- 20:10. The later game's 400 turns ended (turn 854, no skipped turn): Pewter City → Route 3 (204
  turns) → Route 4 and its Pokémon Center → Mt. Moon 1F, B1F, B2F; Wartortle Lv 16 → 21, goals
  "Explore Mt. Moon", "Find the exit from Mt. Moon". The harness tracks no milestone past the Boulder
  Badge. Resumed at once from `run3` (still `2e1a44a`) with budget 3000, log `later_game2.log`, task
  `bd7unbiqm`. Four reading agents audit it (455 to 854) and the long game (311 to 1319).
- 20:45. Audits back. Long game: the places list ("and 6 more") and the go_to suggestions (cut at 8)
  never named Pallet Town; the ladder parked the parcel goal on the old man's stop and the lab goal on
  the lab door; 39 re-sends of the waiting parcel goal were refused (about 150 turns with no goal); a
  side goal's lab coordinates were read as Viridian's. Later game: no unread screen, ladders walked
  right, 8 trainer battles fine; Route 3 lost about 180 turns to a north-side target 40 to 67 steps
  west while the exit was 10 steps away; Encore told as a failed choose; since T800 the 12B paces a
  closed pocket of Mt. Moon B2F (still at 876). Fix packages: WP8.19 (`fix35`: places, go_to names,
  goal notes, ladder blocks, waiting goals) and WP7.36 (`fix36`: Route 3 target, Encore, the pocket).
  The live run is left alone.
- 20:30 check. Alive at turn 910, all 56 resumed turns in Mt. Moon B2F (the closed pocket), Wartortle
  Lv 22 paralysed 39/66, 1 badge; 1 skipped turn (888, not_json), no server errors. At 910 it was at
  (19,31), two tiles from the ladder back up. Nothing new to verify.
- 21:40. WP8.19 and WP7.36 reviewed and merged (agents' own worktrees; `fix35`/`fix36` unused).
  Emulator-free 2,805 passed; touched ROM tests 178 passed. Full suite still owed in a gap. The live
  run keeps its pinned code (`run3`, `2e1a44a`).
- 22:30 check. Alive at turn 1331. Mt. Moon throughout: out of the B2F pocket at about 919, then
  B1F/B2F/1F; whited out at 1230 (Wartortle used WITHDRAW at 3 and 1 HP) and was taken to the Route 4
  Pokémon Center, walked straight back into Mt. Moon; now on B1F. Wartortle Lv 24, 51/71, 1 badge.
  Skipped turns 888 and 1210 only, no server errors. The white-out feedback (WP7.34) read right.
- 00:30 check. Turn 1703: 460 turns on one part of Mt. Moon B1F (ladders (43,21) to 1F and (26,36) to
  the B2F pocket), Wartortle Lv 26, skipped 888, 1210, 1366, 1469, no server errors, no unread screen.
  Stopped with a save at 1705; full suite on `39e24ec`: 3,375 passed, 7 skipped. Resumed on the new code
  from `run3` (pinned `39e24ec`), budget 3000, log `later_game3.log`, task `bwmnyzqbw`, run
  `runs/20261203-004056_*`. Turn 1706: the places line now names 1F's unused stairs (19,14), but the
  target still says "Nothing left here. In Pewter City (4 exits away) ...: the door at (25,4)"; WP7.37
  (agent) checks why 1F's stairs are not named.
- 00:55. WP7.37 merged (the 1F line had timed out and been set aside behind Pewter City; "as good" now
  ranks by kind, then exits away; checked in the emulator that 1F's (19,14) leads to new ground).
  Emulator-free 2,809 passed, target/explore ROM tests 190 passed (no full suite since 39e24ec). The game
  was stopped at 1749 (still B1F) and resumed from `run3` pinned at `919a047`, log `later_game4.log`,
  task `bj7u8n2eo`.
- 02:30 check. Alive at turn 2044 (294 turns on WP7.37). The 1F line was shown 11 times and the 12B
  went on to parts of B1F, B2F and 1F not walked before; whited out again at 2028 (Wartortle at low HP
  into a wild Paras), healed at the Route 4 Pokémon Center and bought the Magikarp there (2035, YES; the
  nickname question then NO), now Wartortle Lv 27 full, Magikarp Lv 5; 1 badge; skipped 1824, 1958; no
  server errors, no unread screen. Open, not a fault by the documented order: from about 1798 the
  "elsewhere" line names Pewter City's unused door (kind 1, 4 exits away) on 127 Mt. Moon prompts,
  ahead of unseen sides of the Mt. Moon floors (kind 2), since kind ranks before distance (WP7.24).
- 04:30 check. Alive at turn 2381, all in Mt. Moon and the Route 4 Pokémon Center; it beat a Team Rocket
  grunt at 1796 (Zubat, Ekans) and met the fossil excavator; whited out at 2272; Wartortle Lv 29, Magikarp
  Lv 5; 1 badge; skipped 2330 only; no server errors, no unread screen. 212 of the last 337 turns on
  B2F (x 20-39, y 20-29), where the line said "Nothing left here. In Pewter City ..." on 142 prompts.
  WP7.38 (agent) checks whether that is true and measures ranking a nearer unseen side over a far unused
  door.
- 05:40. WP7.38 merged: "Nothing left here" on the B1F and B2F parts was true (both closed), but the
  line named Pewter City's unused door over 1F's unseen sides; places now rank by exits away + 2 per
  kind step. A line-only walker from the 2350 save got through 1F, a new part of B1F and B2F's large
  region to two fossils that close the corridor to B2F's ladder (5,10). Full suite on `ad9266a`: 3,392
  passed, 7 skipped. The game was stopped at 2540 (Route 4 Pokémon Center) and resumed from `run3`
  pinned at `ad9266a`, log `later_game5.log`.
- 06:30 check. Alive at turn 2688 (148 turns on WP7.38). Mostly back in the B2F pocket (110 turns),
  where the line now says "Nothing left here. In 1F ..." (86 prompts); 1F's south and west sides named
  9 times while there. Wartortle Lv 30, Magikarp Lv 5, 1 badge; no skipped turn, no loss, no server
  error, no unread screen. Nothing new to verify.
- 08:30 check. Alive at turn 3031. 331 of the last 343 turns in the B2F pocket; whited out at 2827,
  healed, walked straight back down to the pocket (2840). The line names 1F on 177 of its prompts (the
  rest are battles or menus); the 12B does not follow it. Wartortle Lv 31 24/89, Magikarp Lv 5, 1 badge;
  skipped 2739, 2955; no server error, no unread screen. A model pattern, no harness fault found.
- 10:30 check. Alive at turn 3342. Still the same B2F pocket (234 of 311 turns, y 26-28, its ladder
  (17,31) used 48 times) and the B1F part above it; whited out at 3124. Wartortle Lv 32, Magikarp Lv 5,
  1 badge; no skipped turn, no server error, no unread screen. The exits list says "no way found from
  here" for B2F's other two stairs, which is true. A model pattern.
- 11:40. Alive at turn 3530. After the white-out at ~3500 a `go_to "Mt. Moon - B2F"` went 1F, B1F
  (17,5) and down the stairs (31,11) into B2F's north part, the first time since ~1797; it took TM46
  Thief there. Stopped by the user's request at 3537 (`manual_003537.state`) for a full audit.

## Full audit of the 12B's later game (Dec 3, turns 455 to 3537)

Seven readers (one per ~440 turns, digests in the scratchpad's `audit_full/`) and one behaviour analyst
over the raw records. Claims marked verified were checked by me in the logs or the code.

What the model does (counts from the records): 298 battles (285 wild, 13 trainer); every one fought to
the end except one RUN with Magikarp (2786); 0 Poké Balls thrown though 5 were held all game; no
reply mentions catching. Wartortle was paralysed on 1,973 of 3,083 turns (64%, verified), in 8
stretches each ended only by a white-out (8 white-outs: 1230, 1768, 2028, 2272, 2523, 2827, 3124, 3502;
¥3,616 lost); it believes paralysis means "can't move" and stalls with Withdraw (111 uses, 45 already
boosted) and Protect, and believes the Antidote cures it. 28 tries of 0-PP moves. It walked out to heal
by itself once (731). Magikarp bought at 2035 on impulse, never trained, used only as a faint
replacement (Splash). TMs (Rock Tomb, Bullet Seed, Thief) and the Escape Rope (from 2079) never used.
Goals: no aim beyond the cave after 564; "Check the item ball at (24,6)" (no way from the pocket) held
~1,250 turns. The target line was followed on 3% of the turns it was shown; direction buttons on 84%
of field turns. Stale memory ("A, DOWN, A for Bubble", "Tackle" after Tackle was forgotten) shown as
matching in every battle.

Harness faults and gaps found (to fix: WP7.39 game side, WP8.20 core and status):
- Verified: under `menu_choice` the action menu drops "FIGHT opens the move list with the cursor on
  X" (`mode.choice_text`); the model sends FIGHT then raw A or DOWN A and gets the remembered move
  (Protect to 0 PP at 3148-3434, Withdraw 2093-2095); ~120 turns across the game.
- Verified: "could not move: blocked at (41,36)" names the player's own tile, not the wall (41,37)
  (T1342/1344); the model wrote its own tiles into memory as walls.
- Verified: Route 4 Pokémon Center 2F stairs (1,6) "not used yet" after arriving by them (Teala's
  scene moved the player before the arrival was recorded, T2041); `go_to` Mt. Moon refused at 2052.
- To check: the skipped-turn text says "one JSON object and nothing else" for a single object with a
  syntax error (`{"DOWN"}`, `{"DOWN", "count": 2}`): 9 skips and ~15 retries; the goal note says only
  "off screen" for (24,6) where the explored text says "no way found from here"; no repeat note for an
  identical failed walk (25,21) x11; escalation repeats are case-sensitive and count go_to re-sends the
  feedback asked for; an item ball is "someone or something"; the walk-around refusal names a
  hypothetical end tile; "It won't have any effect" does not say the item was kept; confusion is not
  in the battle facts.
- Open, not assigned: B2F is one place for two parts with no walk between them, and `go_to` does not
  say which part it brings the player to; the TM Case screen is still unread, so a TM cannot be taught;
  item descriptions are not shown; a resume's first turn has no history (the 12B re-healed at 2541).
