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
