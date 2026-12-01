# Plan for the second unattended stretch (Nov 30, 21:00 to about Dec 1, 17:00)

The user is away for about 20 hours and the machine is free. This is what was agreed on the evening
of Nov 30, 2026, and the log of what was done. The first stretch is in
`docs/plan_2026-11-30_unattended.md`.

## What today showed

- The harness is enough for a capable model: Claude Haiku 5.5 through OpenRouter, with the ladder's
  help, won the Boulder Badge at turn 454. With `baseline` help it had only the starter and the
  rival battle by turn 200, and with `pixels_only` it did not leave the bedroom.
- The large hosted models know the first hour of the game from memory (10 and 11 of 12 on
  `tools/probe_knowledge.py`); the small ones know the famous parts and not the parcel or the old
  man (5 to 7 of 12), which is where they stall.
- One game per setup says nothing: hosted Qwen3.6 35B with the same help got its starter at turn
  27, 42 or 176 depending on the seed.
- Text added to the prompt (goal notes, the event log, the target under the goals) was true and
  was not used by the models that saw it. Reflections with thinking at a 2,000 cap give the same
  result as without, 13 minutes slower per 190 turns.

## Decisions (the user's, Nov 30 evening)

1. No bigger local models tonight: "for now I'd like to see if we can get it working with a smaller
   model."
2. Stronger help, each behind its own switch:
   - Menus by name, the user's idea: "in battle we could ... do away with the actual GBA control
     interface and use a format more like: battle started! Choose an option: Fight / change pokemon
     / item / run, and then if it chooses fight, it is presented with the moves ... This doesn't
     actually give the llm any additional info, but it streamlines the interface a lot." Built as a
     reply action `{"choose": "NAME"}` on any menu the harness reads, with the menu shown as a list
     (`menu_choice`, WP7.29). Plain "repeat a move" is not built: "it might just result in models
     spamming a single move."
   - Forced-choice reflection: "some sort of forcing of goals is needed, because the small models
     aren't capable of handling them without help" (`goal_review`, WP8.17).
   - "The game asked" line (`asked_line`, WP7.30).
3. Reflections without thinking (`model.thinking_reflections = "none"`) for tonight's configs.
4. Testing from save states: "rather than doing lots of 200 turn runs, we could test for specific
   things with save states ... Some full runs are still useful data, but not every test needs to be
   one." Built as a bench of short tests with pass conditions and several seeds (WP5.4). Battles
   use real saves from today's hosted runs (the operator commands cannot make a team).
5. OpenRouter: $2.67 left of $4.83. No more runs that only check consistency. Use it for quick
   shake-downs of bench tests on hosted small models (cents each); keep at least $0.50.

## Order of work

1. The 12B's third arm (thinking cap 6,000) ends; merge `orch` into `main` with the full suite;
   push.
2. Long local chains run from a worktree fixed at one commit (`.claude/worktrees/run-*`), so that
   merges into `main` never change code under a run.
3. While the four packages are built: the 12B from its turn-300 save (ten turns before the Mart),
   with and without `event_log` + `goal_check`, three seeds each, 150 turns, pass
   `pokedex_obtained`.
4. Review, verify and merge WP7.29, WP8.17, WP7.30, WP5.4; shake each down on a hosted small model.
5. The bench on the local small models (Gemma 4 12B first, then Ornith 1.5 9B, Qwen3.5 9B, Gemma
   E4B): each test with the ladder's help, then with one new switch at a time, three seeds each.
   Battles first (short), then the errands.
6. Two or three full 300-turn games of the 12B with whatever the bench shows helps, as a check that
   the pieces work together.
7. Audit every run (a reader per run or per bench table); verify each "harness wrong" claim before
   fixing; fix on a branch; merge between runs.
8. Before the user returns: the bench table, the results page, and a short summary.

## Rules for the night (unchanged)

One local model server at a time; no full test suite while a local model is generating; never
change code under a live run; nothing written into run folders by hand; push only `main`; the key
in `api_key.txt` goes only into `OPENROUTER_API_KEY` for a run's process.

## Log

- Nov 30, 22:05. Built on `orch`, each reviewed and tested there (2,710 emulator-free tests pass):
  - `model.thinking_loop_cut` (core): a capped thinking call is stopped once 10 of its last 12
    sentences were written before in the same thinking. Over the 1,488 logged thinking texts it
    stops a looping one at a median of about 1,200 tokens; 15 of 1,110 that ended by themselves
    would have been cut, each after such a loop. The 12B's third arm (cap 6,000) had 6 of 7
    reflections cut at the cap with 62 to 97% of the last 6,000 characters repeated, so there is no
    cap that helps; the one that finished used about 2,400 tokens.
  - WP7.30 `asked_line`: "10 turns ago, in Viridian City - Mart: "... His order came in. Can I get
    you to take it to him?" You were given Oak's Parcel, which is still in your bag." It stands
    while the item handed over is held, survives a resume from the turn of the scene, and misses
    Mom's line (no state change).
  - WP8.17 `goal_review`: every goal gets keep, done or drop in each reflection, with how many
    reviews it has been kept through; `prompt.goal_review_keeps` 3; `prompt.goal_review_limit`
    "plan" (keep needs a new plan) or "drop" (keep is refused; unanswered, the harness sets the
    goal aside and says so; a rewording is refused until there is progress). The real 12B on six
    rebuilt prompts: in "plan" mode every verdict was keep; in "drop" mode all 7 goals at the limit
    got done or drop (5 "done" though unfinished) and the new goals were concrete ("Explore the
    north edge at x=12..13").
  - WP5.4 the bench: `tools/bench.py list|run|report|build`, 14 tests in `states/bench/` (B1 to B7
    battles, E1 to E6 errands), pass and fail conditions from RAM (`battle_won`, `battle_lost`,
    `whited_out`, `healed`, `entered:<MAP>`, ...), a failed trial ends at once.
  - WP7.29 `menu_choice`: `{"choose": "NAME"}` on every menu the harness reads; the menu shown as
    a list. 300 random picks landed in a soak.
- First bench runs, hosted Qwen3.6 35B, battles B1 to B6, three seeds, buttons against
  `menu_choice`: identical pass rates (B1, B2, B5, B6 3/3 in both; B3 low HP 0/3 in both, the model
  attacks and faints; B4 Route 22 rival 0/3 in both, perhaps not winnable with that team), 1 to 2
  fewer turns in two tests. The model used `choose` for nearly every battle action at once, with 2
  failed picks in about 150. $0.15. OpenRouter: $2.30 spent, $2.53 left.
- 22:58. Chain step 1, the 12B's battles, three seeds, buttons against `menu_choice`: B1 3/3 and 3/3
  (a loss passes it), B2 3/3 and 3/3, B3 low HP 1/3 and 3/3, B4 0/3 and 0/3, B5 bug catcher 0/3 and
  3/3 (9 turns each; the base arm ran out its 30 turns twice), B6 3/3 and 3/3. Read turn by turn:
  - B3 is the interface. In the base losses the model wrote "I should use a Potion" and sent
    B, A, RIGHT, A, which opens FIGHT and uses Growl. With `choose` it sent BAG, POTION, USE, its
    Pokémon. No pick in B3 or B5 failed.
  - B5: the base arm found TACKLE with no PP, used TAIL WHIP over and over, and opened the bag and
    the Pokémon list without using them; it reached BUBBLE on turn 24, on turn 27 and never.
  - Caveats. The list shows every move's type, which the screen shows only for the move under the
    cursor (PP is in the facts in both arms). At temperature 0.2 the three trials of a test are near
    copies of each other, so 3/3 is weaker than three independent wins. B4 cannot tell the arms
    apart (level 7 Bulbasaur against a level 9 Pidgey, then Charmander) and is left out from here.
  - Built for it: `prompt.choice_types` (default true; false leaves the types out; checked on the B5
    save; on `orch`, 2,711 emulator-free tests pass) and `configs/bench_12b_choice_notypes.toml`.
    Queued after the chain, from a second fixed worktree (`run2` at `ba00c8a`): B3 and B5, ten seeds,
    buttons, `menu_choice`, `menu_choice` without types.
  - `bench.py report --since` takes YYYYMMDD only; a time after the date matches nothing.
- 23:06. Hosted Gemma 26B, two seeds a side, base against `goal_review` ("drop"): E2 1/2 and 1/2 (111
  and 106 turns), E4 1/2 (39 turns) and 0/2. No gain seen; two seeds cannot show a loss either. No
  skipped turn. OpenRouter: $2.73 spent, $2.10 left. Read from the logs:
  - The limit counts reviews, and notices bring them in bursts: over the 26B bench runs four
    reflections in a row span a median of 32 turns, and fewer than 25 in 13 of 40 cases (the 12B's
    Nov 30 runs: median 36, 7 of 25). In one E4 game reviews at turns 73, 83, 85 and 90 forced off
    "Find Professor Oak" and "Explore the boundaries of Pallet Town (North, South, East)", the goal
    that leads to Oak, 17 turns after the first review. Whether that cost the game is not shown.
  - Built on `orch` (`685ed69`): `prompt.goal_review_turns` (default 0: as before), the reviews in a
    row must also span that many turns. 2,712 emulator-free tests pass; not yet run with a model.
    `configs/bench_12b_review40.toml` is the review arm with 40. The running chain's review steps
    (3, 5, 6) use the version without it.
  - One game (E2, review, seed 1001) took the prompt's own example, "Come back to the bakery in the
    morning", as its goal after a reflection whose reply was not JSON, and kept it for at least two
    reviews. It is the only run of all in `runs/` whose replies contain it. Not fixed.
- 23:26. Trimmed: at about 15 s a turn the errand queue was at most about 22 h. Chain steps 3 to 6 were
  taken off before they started (the parcel step was left running, its parent script stopped; no
  trial was cut). The new order is in `docs/goals_2026-12-01_night.md`. Not run because of it: the
  review arm with the old limit, E3, E5 and E6.
- Dec 1, 04:44. E1 (the parcel), the 12B, three seeds a side, 200 turns: base 0/3, `asked_line` 0/3.
  No difference in the result. Read from the logs, the line did change what the model was trying to
  do: with it "parcel" is in 140, 146 and 8 of 200 replies (base: 0 of 600), and two of the three
  games wrote the goal "Deliver Oak's Parcel to Professor Oak" within two turns and kept it to the
  end. Those two looked for Oak in Viridian City's houses and School, and no reply in either names
  Pallet Town. The lab was named on 28 to 118 of the 200 prompts, in the base games' too, almost
  only as the tag of two old side goals. One base game (seed 3) walked to Pallet Town and back
  looking for a "fat man at (13,17)". Three seeds, near copies at temperature 0.2. Two skipped
  turns in 1,200 (both `not_json`). Readers are auditing the six games; their findings follow.
- Dec 1, 04:55. The audit of the six E1 games (two readers; every claim below checked in the code or
  the logs by me unless it says otherwise). It qualifies the entry above: all six games carry a
  memory from the save, "Prof. Oak: He is next door to my house and is looking for me. (written in
  Pallet Town, turn 3)", shown on every prompt (reader's count), and two games quote it when they
  search the Viridian house. The place list is cut before it reaches Pallet Town (reader's reading).
  So E1 tests a model with a misleading memory, and the result cannot be put down to the model not
  knowing where Oak is. The third asked game did name "the Professor's house in Pallet Town" once,
  at turn 312 (reader's quote).
  - Fixed on `orch` (wording only; emulator-free tests pass, not driven in the emulator): "Next to
    you" called a room's wall "blocked in the next place"; a way around said "to (7,6)" when someone
    had stepped there and the player stood beside it; "moved there from (33,26)" for a person back on
    (33,26). Last two confirmed in the logs, the first in the code.
  - Open, not fixed: exits of another floor that no walk reaches are still listed as untried (Pokémon
    Center 2F, about 14 failed walks in one game, reader's count); from the stair landing the 2F hall
    reads as blocked or "no way" because of levels (reader's finding, not driven by me); an item ball
    clears every stop, so one 41-step walk into the old man had no warning (seen in the log; the rule
    is WP7.19's and deliberate); UP on a yes/no already on YES says "Nothing changed" (reader);
    goals from another place are judged against this one.
- Dec 1, 05:41. B3 and B5, the 12B, ten seeds a side (seeds 1 to 3 of base and choice are last
  night's). Passed, median turns of the passes:

  | Test | buttons | `menu_choice` | `menu_choice` without types |
  | --- | --- | --- | --- |
  | B3 low HP | 5/10 (13) | 10/10 (8) | 10/10 (8) |
  | B5 bug catcher | 2/10 (15.5) | 10/10 (9) | 10/10 (9.5) |

  - Fisher's exact, two-sided, buttons against names: B3 p = 0.03, B5 p = 0.0007. The two tests were
    picked because seeds 1 to 3 looked good, so the seven new seeds are the fair count: B3 4/7
    against 7/7 (p = 0.19), B5 2/7 against 7/7 (p = 0.02). So B5 is shown, B3 points the same way and
    is not shown alone. The p-values treat seeds as independent; they are not quite (B3 choice has
    the same action list for several seeds; two base losses are the same single turn).
  - The gain is not the types. The control is real (type text on 10 and 26 prompts of the types arm,
    0 in the other), and on B3 it gave the same actions on every seed.
  - Read turn by turn, all eight base losses and time-outs among the new seeds (three B3, five B5):
    the model writes what it wants and presses the wrong thing. B3: "I should use a Potion", then
    B, A, RIGHT, A (Growl), or A for the bag. B5: it wants BUBBLE and sends DOWN (or DOWN x2, or
    RIGHT x2) and A from a cursor it misplaces, which opens the Pokémon list or the bag, or repeats
    TAIL WHIP. The feedback was true in each. No harness fault found in those eight; the winning
    games of the choice arms were counted, not read.
  - Limits: two battles, one model. Names also let FIGHT and the move go in one reply, so turns are
    not comparable between the arms; pass rates are. Whether it helps a whole game is not tested yet.
  - `prompt.choice_types` becomes false by default on `orch` (the user's condition was that the
    format gives no additional information). `bench_12b_choice.toml` says true, so it means the same.
- Dec 1, 07:21. E4 (the starter from outside), the 12B, two seeds a side, 100 turns: base 1/2 (69
  turns), `goal_review` "drop" with the 40-turn minimum 0/2. Two seeds show neither a gain nor a
  loss. No skipped turn. The limit never fired in either review game, so the forced drop was not
  tested: at some review in each the stretch counted as progress and restarted the count (turn 118:
  3 new of only 5 turns; turns 99 and 133 in the other). "Find Professor Oak" was kept at every
  review read. The 40-turn minimum itself does what it says. The progress test has the burst fault
  too: a stretch of five turns can clear a goal's count. Not fixed.
- Dec 1, 07:31. CORRECTION to the entries of Nov 30 23:06 and Dec 1 04:44, 04:55 and 07:21: the
  arms were not one switch apart, which the goals sheet asks for and I reported. From the recorded
  `config.toml` of the runs: the asked arm is `asked_line` + `event_log` + `goal_check`; the review
  arms (12B and hosted 26B) are `goal_review` "drop" + `goal_check`. The base arm has none of them.
  (The configs' own comments say so for the asked and hosted review arms; I did not read them.)
  - So what E1 showed, the goal "Deliver Oak's Parcel" in two of three games and "parcel" in 140, 146
    and 8 replies, belongs to the three together. The event log also names the parcel on every
    prompt; which of them did it is not known. E1's, E4's and the hosted preview's "no gain seen"
    is about the bundles too.
  - Not touched: the `menu_choice` arms differ from base by that switch only (and `choice_types`).
    `choice_types` in a base config is inert.
  - E2 is the same comparison; its review half has not started and is replaced by a clean arm.
- Dec 1, 07:33. E4 audit (one reader; claims 1 and 2 and the "someone" wording checked by me in the
  logs, the rest is the reader's). None of the four games followed the north target much (reader:
  3 of 16 lines in the game that passed, which also pressed UP after reading the sign beside the
  opening; 0 of 25, 25 and 16 in the others).
  - Fixed on `orch`: an item ball in the way was told as "someone stands on (9,4)".
  - Open: a side counts as seen from a partial view. In base seed 1 the player stood at (3,2) at turn
    108 and the north dropped out of "Not seen yet", though the opening at x12-13 had not been on
    screen. Open: the north line gave way to the south after about 25 shown acts in both seed-1
    games (a known timeout), once as the player stood at (13,5), next to the opening. Open, reader
    only: a reflection's untried list is one act old; a goal can stand in both side goals and
    set-aside (seen by me on turn 79 of the last game); `side_goals` sent in the review's form are
    dropped without telling the model.
  - E2: the review half was swapped for `bench_12b_review40only.toml` (`goal_review` alone, 40 turns,
    "drop"; run from `run4`, which is `685ed69`, the code of the base half, plus the config). One
    new trial of the bundled arm may start and be cut within seconds at the swap.
- Dec 1, 09:34. E2 so far (12B; pass: Viridian City within 150 turns). Base 0/2, clean review arm 1/1
  (118 turns), its seed 2 running. The swap worked: the old review arm's stub played one turn, was
  stopped and is not counted. Checked: `config.toml` of base and clean arm differ by `goal_review`,
  `goal_review_turns` and `goal_review_limit` only (and folders), same start state, code equal but
  for the config file.
  - The pass is not the forced drop's work: no goal reached the limit and no follow-up was asked in
    that game. At the turn-112 review it kept "Talk to the spiky-haired boy"; at 132 it gave three
    goals "done" (the verdicts the review asks for, none forced at a limit) and wrote "Explore Pallet Town to find the next objective", and reached
    Route 1 at 169. Base seed 1 replaced the same boy goal at 112 unforced and reached Route 1 at 185,
    then lost to a Pidgey and was sent home; base seed 2 reached it at 173 and turned back for its lab
    goals. So both arms leave the lab at about the same time; the difference came after, and one game
    does not say whether the review made it. Reader audit follows when seed 2 ends.
- Dec 1, 10:13. E2 done: base 0/2, clean review arm (`goal_review` alone) 1/2, passed at 118 turns. Two
  games a side cannot tell these apart: no difference shown. The limit fired in none of the 12
  reviews, so the forced drop is untested in play in every run of the night. Audit by one reader;
  marked (v) is checked by me in the logs, the rest is the reader's.
  - The stale boy goal left the goals at turn 113 (r1: the model's own false `done`, "I've already
    talked to the spiky-haired boy" (v)), 112 (b1), 157 (r2, review "drop"; put back by the model's
    own reply at 158 as a side goal (v), where it stayed) and 167 (b2, own reply). With and without
    the review it went early on seed 1 and late on seed 2.
  - The pass: at turn 217 at the dead end (19,2) the model followed the target's line west to the
    north edge (v). Base seed 1 went the other way there and lost to a Pidgey at low HP; base seed 2
    turned back for lab goals; review seed 2 ran out of budget about 4 tiles from that edge (reader).
  - `goal_check` was off in all four. Its line "the spiky-haired boy has left this place" was logged
    in 12, 67, 13 and 56 turns and shown in no prompt (v), so E2 tests giving up a goal after empty
    tiles, not being told. A single-switch `goal_check` arm is the obvious next test of E2; not run.
  - Base seed 2's 6 skipped turns (v: 128, 140, 142, 144, 145, 209): reader: five are JSON with an
    unclosed `goals` list and copied `[in X; written turn N]` tags (seen by me at 128), one truncated.
    Likely harness-made: the tag ends in a bracket. Known skip pattern; now with a cause to test.
  - Base seed 1 spent its last 25 turns on "Heal Bulbasaur" at full HP. The result line gave
    "HP 4→0/22 (fainted)" and never that the party was healed at home; the facts and Mom's text do
    (v). Open, small: say in the result that the party was healed.
- Dec 1, 10:13. Full suite on `orch`: 3,252 passed, 7 skipped (9:05). `orch` merged into `main` at
  `1a1b4d9` and pushed (`choice_types`, `goal_review_turns`, wording fixes, docs). 12B server stopped,
  Ornith 1.5 9B started (Vulkan), goal 6 runs from the new worktree `run5` at `1a1b4d9`: B3 and B5,
  base against choice, ten seeds, 40 trials, text only.
- Dec 1, 10:52. Ornith 1.5 9B (text only, ten seeds; arms differ by `menu_choice` only, code `1a1b4d9`),
  passed: B3 buttons 6/10, names 4/10; B5 buttons 5/10 (4 of the rest ran out of turns), names 5/10
  (1 out of turns, 4 lost). No gain from `menu_choice` on this model in either battle. So the 12B's
  gain (5/10 to 10/10 and 2/10 to 10/10) does not carry over to a 9B, though all ten seeds were used.
  - Why they differ on B3, from the replies: the 12B with names used its Potion in all 20 games
    (BAG, POTION, USE, BHGGG) and won all; the menu removed its trouble with keys. Ornith with names
    never opened the bag in the ten B3 games: it sent FIGHT and TACKLE at 6 HP and lost six. The
    interface carries out a decision; it does not make one.
  - To look at: the menu's last line shows an example with the first entry's name, `Send {"choose":
    "FIGHT"} to pick one.` It may steer a weak model to the first entry; not tested. Whether the
    buttons arm was luckier is not settled by ten seeds (6 vs 4).
  - Qwen3.5 9B (served from the registry as `qwen35-9b-heretic-v2-eq-v5.1`, the same file as the
    ladder's) runs now from `run5`, same 40 trials. A reader is on the Ornith games.
  - Between the two models more than size differs: the 12B had the screenshot, Ornith is text only.
    The comparison of arms is within a model; the comparison of models is not clean.
- Dec 1, 10:58. Ornith audit (one reader, all 40 games but one read through; (v) checked by me).
  - HARNESS WRONG (v): under `menu_choice` the prompt says "a choose can pick from a menu the one
    before it opened" and shows Buy then Rope as the example, but a reply's chain goes on only from
    FIGHT to a move; after BAG the act stops (`dialog_changed`), so BAG, POKé BALL, POKé Ball runs
    BAG alone (104409 turns 4 and 6). It is in every `menu_choice` arm of the night. It costs turns,
    not a wrong press. Not fixed yet: the fix (let a `choose` go on when the menu just opened has its
    entry, or make the sentence true) changes acts or prompts, and the 12B games should run on the
    code the bench results come from. Recommended next.
  - What `menu_choice` did on Ornith (reader): the button arm's B5 failures were mostly right
    intention, wrong keys, as on the 12B; those went to none. All 11 failures with names are wrong
    intentions: no healing at 6 HP, TAIL WHIP and WITHDRAW used as attacks up to 10 times running,
    trying to catch a trainer's Weedle. So it fixes the hands, as on the 12B. What is left is the
    judgement, where the 9B is weaker. Of the user's worry: spamming one move is seen (TAIL WHIP
    7, 7, 8 and 10 in a row), but the same happens with buttons (8 and 9).
  - No wrong press in the choice arm, no name that matched the wrong entry (reader); all 19
    `choice_failed` lines were true, 12 of them a move named while the action menu was up.
  - MISSING (reader, not fixed): the battle menu's text under `menu_choice` loses "FIGHT opens the
    move list"; the `bad_button` error does not mention `choose` (v, `reply.py`), and Ornith sent
    `{"button": "FIGHT"}`; `walk_to` is offered in a battle, where it cannot run. Copying of the
    menu's example (which names the first entry): no sign in the reasoning; not excluded.
  - Scoring: `battle_ran` is a pass in B3, and one button game passed by pressing RUN while meaning
    FIGHT (reader). Two of the six button passes were `ran`; without them 4/10 won in each arm.
- Dec 1, 11:24. Qwen3.5 9B (text only, ten seeds, one switch apart, `run5` at `1a1b4d9`), passed: B3
  buttons 4/10, names 4/10; B5 buttons 6/10, names 7/10. No difference shown (B5 Fisher p = 1.0). Both
  9B models together: B3 10/20 and 8/20, B5 11/20 and 12/20. In B3 with names it only attacked, like
  Ornith: the ten replies name FIGHT and TACKLE and never BAG.
  - So the gain of `menu_choice` was seen on the 12B only. One way to read it: a model that
    already decides well is held back by the keys, and a model that does not is not helped. Three
    models and two battles do not show it. The battle of the 12B also had the picture.
- Dec 1, 11:24. Goal 6 done (Gemma E4B not run). Qwen's server stopped, 12B back. Goal 7 runs:
  `full_games.sh` from `run5` (code `1a1b4d9`), 300-turn games from the bedroom, in order
  names seed 1001, buttons seed 1001, names 1002, buttons 1002 (names without types: nothing the screen
  does not show), no new game after 15:00. A reader is on the Qwen games.
- Dec 1, 11:28. Qwen audit (one reader; the seed pairing is checked by me from the trial files, the skipped
  turn in the log).
  - B3 was decided by the seed in both Qwen arms: seeds 6, 8, 9 and 10 won and the other six lost, with
    the same attack-only play. So B3 cannot tell arms apart for a model that never heals; it tells
    "does it heal", which the 12B did with names. Healing first would win by arithmetic (reader, not run).
  - B5: the four button time-outs were right intention and wrong keys (DOWN from the action menu
    opened the party, 20 to 25 turns lost); names: three losses, all TAIL WHIP used as an attack
    (runs of 5, 6 and 14; in the buttons arm it was used once). So on B5 names removed the key
    failures and brought the wrong-move ones: with buttons the cursor stays on the last move and A
    repeats it, which kept it on BUBBLE. Reader's inference, small numbers.
  - No named entry ran another one; no false feedback in the choice arm (reader).
  - Open, small: a bad optional `recall` costs the whole turn (111106 turn 4, the only skip in 40).

12:36. Full game 1 (`bench_12b_choice_notypes`, trial seed 1001, from the bedroom, 300 turns, commit
`1a1b4d9`) ended at 12:34: `left_house` 5, `starter_obtained` 85, `rival_battle_done` 94, no
milestone after that. It took 72 minutes, not the 50 to 60 estimated, so two pairs of 300 turns do not
fit before 16:30. Changed at 12:35, with the base game of pair 1 just started and nothing of it
read: pair 1 (seed 1001) stays at 300 turns a side, and pair 2 (seed 1002) is cut to 150 turns a side.
The comparison over both pairs is of turns 1 to 150 only; only pair 1 says anything after that. The
runner shell was replaced, the running game was not touched, but its exit code will not be recorded
(its own log and `summary.json` say how it ended). Being audited.

12:44. Audit of full game 1 (one reader, all 300 turns; the claims below marked "checked" I read in the
records). No skipped turn. By the reader's count 24 `choose` items, none failed and none picked
anything but what it named; three battles won with TACKLE.

- Why nothing after 94 (reader): the goal "Go to Professor Oak's house" from turn 5 to 300 except 58 to
  69, with the lab entered about 30 times; four escalations and none retired it. It turned back from
  Route 1 at 115 for that goal. The same pattern as the earlier 12B games; `menu_choice` does not touch
  it. 
- HARNESS WRONG, checked, not fixed: at turn 126 the player stood on Pallet Town's north edge, which the
  same prompt says leads to Route 1, and the target read "The north side of this place has not been
  seen: (15,2)". The memory saved at turn 150 has x3 to x19 of rows 0 to 5 at least as seen, and unseen
  only tiles in the two top corners. The first sentence is false as written, and a side outranks
  "elsewhere", so corners hid Route 1. My count: this sentence (five tiles) on 105 prompts after turn
  125. The opposite of the known fault (a side counted as seen from a partial view). The target was
  followed rarely (reader: 17 exact walks of 284), so what it cost is not known. In both arms.
  Proposed: a side whose edge the player has crossed is not "not seen"; say "corners" or rank it below
  "elsewhere".
- Checked, design question for the user: at 291 the model sent the Oak goal in `done` and in `goals` in
  one reply, so it was kept (`also_listed`, a rule made after a game lost its parcel goal the other
  way). Four errands at 68 likewise. Whether 291 was a real wish to drop it cannot be told.
- Checked, minor: at 114 the place note "Route 1 has wild Rattata." was refused as a restatement at share
  0.5, the limit itself.  That it was judged against facts holding the battle's Rattata is the reader's
  reading. "It repeats what you are shown every turn" is then not true once the battle is over.
- Reader wrong, checked: "the log cannot tell a loop cut from a cap cut". `extra.thinking_cut` says
  "loop" at 62 and "cap" at 229.
- Not counted as faults: heal after the rival battle not told (the twin of the known lost-battle one);
  escalation's "went on the same way" over a window that began before the goals changed (not checked).

13:58. Full game 2 (`bench_12b_base`, trial seed 1001, 300 turns) ended at 13:47, played to its budget (exit
code not recorded, see 12:35): `left_house` 4, `starter_obtained` 68, `rival_battle_done` 86, no
more. No skipped turn, one invalid reply. The recorded configs of pair 1 differ by `menu_choice` only.

| Pair 1, checked in the records | names | buttons |
| --- | --- | --- |
| Milestones | 5, 85, 94 | 4, 68, 86 |
| Rival battle | won, 6 turns | lost, 13 turns |
| Wild battles | 2 won (4 and 3 turns) | 2 won (8 and 16 turns), 1 lost (4 turns, sent home) |
| Turns in battle | 13 for 3 battles | 41 for 4 battles |
| Furthest place | Route 1, south part | Route 1, south part (reader) |

Turns are those whose prompt had the opposing side. The battles are not the same battles, and one pair is
one pair: it looks like what B3 and B5 showed, and does not show it for whole games. `rival_battle_done`
is set by a loss too, so the milestones hide the difference. Neither game got past Route 1: what stops
them is the goal (names: "Go to Professor Oak's house" to the end; buttons: "Find a way to heal
Bulbasaur" from 143 at 21/21 HP to the end, by its reader), not the menus.

Audit of game 2 (one reader, all 300 turns):

- HARNESS WRONG, checked and reproduced, fixed on `orch`: at 136 the model sent the goal "Explore the
  north of Route 1" again and "Explore the south of Route 1" in `done`; the loose match took the north
  goal off and 137 read "You have no goal now". At 195 the sign at (16,16) took off the side goal of the
  sign at (5,14). Only goals new in a reply were protected. Now every goal the reply lists is, and two
  texts with different numbers never match. Two tests, both failing on the old code; 2,715
  emulator-free tests pass. North for south can still happen when the reply leaves `goals` out. Side
  effect: a goal reworded with other coordinates counts as a new goal, also for the review limit. All
  runs so far, both arms, had the fault.
- Checked, not fixed: no repeat note for look-at tiles (23 turns read the "crammed full" bookshelves); a
  walk-around that ends by opening a sign does not say so (238).
- From the reader, not checked by me: the lab "has a PC" in memory as `saw`, from a man's talk about
  PCs elsewhere; "the south side has not been seen" shown outdoors from 146 to 294 (I saw the line on
  four of those turns, not whether it was false); Route 1 in the notice's untried list on 12 turns and
  never gone to; two JSON objects in one reply (202) not rescued; 20 `also_listed` refusals.
- Known ones seen again: a lost battle's result does not say the party was healed, which is where its
  158-turn healing goal began.

14:27. Full game 3 (`bench_12b_choice_notypes`, trial seed 1002, 150 turns) ended at 14:26: `left_house` 4,
no more, and no battle, so it says nothing of the menus. Being audited. The last game (base, seed 1002,
150 turns) is running.

14:29. Audit of game 3 (one reader, all 150 turns). It looked for Oak in his lab from 16 to 150 (9 entries,
no menu or battle, by the reader); the target named the town's north on 11 turns in town and was
followed on none. Checked by me:

- HARNESS WRONG, checked, fixed on `orch`: at 3 the refused detour called the side stairs at (10,2) "an
  exit mat" (tile class X covers both), and the reflection at 4 stored "The house has an exit mat at
  (10,2) that leads to the outside". Now "an exit mat or side stairs". No test covered the sentence
  and none is added; the suite must still pass.
- Checked, not fixed: that place note was filed under Pallet Town, where the player stood when the
  reflection ran, though the coordinate is the house's. `place_of` stamps entries, not place notes.
- Not faults or not checked: two reflections 1 and 3 turns apart after an escalation (a cost); "UP goes
  back in" right outside the lab, with 8 of 11 exits gone back in. Whether the line invites it cannot be
  told from the log (the replies give the goal as the reason); testable on E4-like saves.

14:57. Full game 4 (`bench_12b_base`, trial seed 1002, 150 turns) ended at 14:56: `left_house` 7,
`starter_obtained` 111, `rival_battle_done` 124 (won, 8 turns of battle), in a wild battle at the
budget (10 turns, Rattata unhurt). The configs of pair 2 differ by `menu_choice` only. The last game.

Both pairs, milestones within the first 150 turns: seed 1001 the same three on both sides; seed 1002
buttons three, names one (its game never met a menu). No advantage of `menu_choice` in milestones; by
them the buttons side was ahead on seed 1002, for a reason that came before any menu. In battles: names
3 won of 3, 13 turns, 4.3 each; buttons 4 finished won 2 and lost 2 in pair 1 (41 turns), and in pair 2 one
won (8), one unfinished (10). 5 finished battles on one side and 3 on the other, not the same battles:
it agrees with the bench and shows nothing by itself.

15:02. Audit of game 4 (one reader, all 150 turns), and what it uncovered. Checked by me: at 96 the model
sent the goal "Talk to Professor Oak" again with "Talk to Professor Oak's Aide" in `done`, and the loose
match (the fault fixed at 13:57) emptied its goals. Turns 97 to 103 read "You have no goal now"; then it
wrote new goals and walked north, where Oak's scene starts (starter 111, by the milestone). So the
fault may have helped the buttons side on seed 1002, the pair where it was ahead: the names game
(seed 1002) kept its goal and never left. That cannot be told from one game. It says a goal
taken away can free a model that keeps re-asking for the same one, which is what `goal_review` with
"drop" is for and has not been tried in play.

I counted the fault over every bench trial since Nov 30 and the four games (a goal or side goal taken off
as done while the same reply listed it): 11 cases. Base E1 3, asked E1 1, base E4 2 (one of them in
the trial that passed), review E4 1, hosted Gemma review E4 1, base open run 3. None in any battle test, none in E2, none with `menu_choice` on
(where the bench has only battles; the two games of it had none either). The battle results stand. E1, E4
and the games are measured with the fault in; their counts are not to be reused as a clean base.

Reader's other findings on game 4: 2 turns of unintended GROWL (146, 147) and 2 that only opened the list
(145, 148), intentions quoted; 89 turns on "Talk to Professor Oak" with 7 lab entries. Not checked by
me: an action after a walk through a door is dropped without saying so (58, 70); refused `done` items in
a reflection are not told. A goal listed and done removed here was the only harness fault of weight.

15:07. Full suite on `a8be95a` (no game running, the idle server left on): 3,254 passed, 7 skipped, 9:14. The
documents commit after it changes no code. Merged to `main` and pushed. The night's work is done; the
summary is `docs/summary_2026-12-01.md`. Goal 7 was done as one pair of 300 turns and one of 150.
