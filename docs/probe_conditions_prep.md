# Goal conditions: the probe's preparation (Dec 3, 2026)

The design is `docs/design_goal_conditions.md`. Its "Test before building" has three steps. This note gives
the results of the two that need no model (step 1, the count, and step 3, the replay with hand conditions as
an upper bound) and everything step 2 needs. No model was called.

Tool: `tools/probe_conditions.py` (`goals`, `build`, `sample`, `replay`, `report`). Data:
`tools/probe_conditions_goals.json` (every goal and side goal, with the hand annotation). Tests:
`tests/test_probe_conditions.py` (20 on the logic, 2 more on the real logs, skipped without `runs/`).

## The four games

| id | run | arm | turns |
| --- | --- | --- | --- |
| g1 | `runs/20261201-112234_gemma-4-12b-it-qat-q4_0_open_run_full` | names, seed 1001 | 300 |
| g2 | `runs/20261201-123454_gemma-4-12b-it-qat-q4_0_open_run_full` | buttons, seed 1001 | 300 |
| g3 | `runs/20261201-134753_gemma-4-12b-it-qat-q4_0_open_run_full` | names, seed 1002 | 150 |
| g4 | `runs/20261201-142620_gemma-4-12b-it-qat-q4_0_open_run_full` | buttons, seed 1002 | 150 |

Goals are read from each turn's `extra.knowledge.changes` and each reflection's `extra.reflection.changes`
(kinds `goals` and `side_goals`). The lists rebuilt from them match the goals every one of the 900 logged
prompts shows (`check_timeline`: no turn differs).

## Step 1: the count

**There are not about 150 goals but 46**: 26 goals and 20 side goals, 34 distinct texts, written on 23
turns (11 play replies, 12 reflections). The 12B writes goals rarely and keeps them long. The design's
estimate was about three times too high, so every share below has wide error bars.

Each entry was judged by hand: `condition` is a condition of the six forms that means what the text says,
with names the game had shown by the write (checked by `check_hand`: all 25 are valid at their write);
`form` is the form that would fit if the names were known; `reason` says why when there is none.
Names known at a write (`known_names`): places entered up to then (full labels, plus the town part of a
label, so "Pallet Town" is known in the bedroom), places an exit line said it leads to, items held, and item
names found in text shown. In these games an exit's destination is named only once it has been used, so
"Route 1" is unknown until the player first stands in it (turns 107, 90, never, 132).

| | entries | a valid faithful condition | a form fits (names aside) | weighted by prompts shown |
| --- | --- | --- | --- | --- |
| all | 46 | 25 (54%) | 31 (67%) | 1,520 of 3,060 (50%) |
| goals | 26 | **8 (31%)** | 13 (50%) | 240 of 1,452 (17%) |
| side goals | 20 | 17 (85%) | 18 (90%) | 1,280 of 1,608 (80%) |

Forms used: `talked` 21, `in` 3, `party` 1; `at`, `have` and `gone` none (the bag held a Potion in one
game, and no goal named an item).

By the design's test ("if under half do, the list is wrong") the list passes overall, just, but only because
of side goals ("Read the sign at (7,1)", "Check the item ball at (8,4)"), which name a tile. **For goals
proper it fails: 8 of 26, and 17% of the prompts that show a goal.** Why the other 18 goals have none:

| reason | goals | examples |
| --- | --- | --- |
| exploring has no end state | 7 | "Explore the house" (4 games), "Explore the north of Route 1", "Explore Pallet Town" |
| a person with no tile (not seen yet, or walks) | 3 | "Talk to Professor Oak" (g3, g4: 146 and 89 prompts), "Find Professor Oak" |
| several things in one goal | 3 | "Check the signs and red devices in Pallet Town" (130 prompts), "Read the signs in Pallet Town" |
| no HP condition | 2 | "Heal Bulbasaur", "Find a way to heal Bulbasaur" (130 prompts) |
| leaving a place: no "not in", and nothing beyond was named | 2 | "Leave Pallet Town" (g1, g2) |
| the place was never named | 1 | "Go to Professor Oak's house" (284 prompts) |

What would cover the long-held goals is not in the list: a way to name a person the game named (Oak), an HP
or "healed" condition, and "not in". Exploring goals have no checkable end by nature.

## Step 3: the replay (an upper bound)

`replay` takes each hand condition and finds the first observation at which it held after the write (state
conditions from the turn's facts; `talked` from the acts in which text was shown, at the tile faced when the
act ended or a tile the feedback names as read or walked next to). With the check the goal would come off
before that prompt. For goals with no condition, a hand `finished_turn` is set where the log shows clearly
when the goal was done (5 cases: Bulbasaur at full HP, the first step into Route 1, Oak's scene, a walking
person first marked "talked to"); those stay shown with the check, so they count against it.

"Goal-turns" counts each prompt once per finished goal it shows.

| | without the check | with it | removed |
| --- | --- | --- | --- |
| goal-turns under a finished goal, all | 1,313 | 413 | 69% |
| of them goals | 263 | 218 | **17%** |
| of them side goals | 1,050 | 195 | 81% |
| prompts whose first goal was finished | 170 | 161 | **5%** |

- 16 of the 25 hand conditions held before the model took the goal off; 6 never held while or after it
  was shown; 1 held on the first observation after its write (the act of the writing reply read the sign).
- The side-goal gain is real but small in effect: they are mostly signs and look-at tiles already read
  ("Check the small red device at (4,1)" read at turn 173 and listed to turn 300).
- What stays under finished goals with the check: "Find a way to heal Bulbasaur" (130 prompts, already at
  full HP when written), "Talk to the person in Pallet Town" (117, no tile), "Talk to the worker at (2,12)"
  (78: the literal tile never held because the worker had walked to (2,9) and (2,10); talked to at 73),
  "Find Professor Oak" (42), "Heal Bulbasaur" (28), "Leave Pallet Town" (14), "Talk to the fat man at
  (14,17)" (4, same tile problem). A `talked` on a tile fails for anyone who walks; the design's "the person
  has left" line would tell the model, but the goal would not come off. Tying the tile to the person standing
  there at the write would fix those two.
- Refused at the write (unknown place): **1**, "Go to Professor Oak's house" (g1 turn 5, shown on 284
  prompts), with `{"in": "Professor Oak's house"}` as the literal condition. Under the user's decision 2 the
  goal stays as free text with a note naming the known places, so the replay cannot say how many of the 284
  turns that saves. No other long-held goal named an unknown place: "Talk to Professor Oak" (g3, 146
  prompts) and "Find a way to heal Bulbasaur" (g2, 130) fail on the forms, not on names.

The design's bar for step 3: "the replay removes at least half the turns spent under finished goals".
Over all entries yes (69%); over goals proper no (17%), and over the first goal, which is what the model
follows, 5%. Step 2 can only lower these numbers.

## Step 2: the 30 prompts

**Chosen before any sampling** (`choose_turns`, frozen as `CHOSEN`; `build` and `sample` refuse to run if the
rule no longer gives the same list): every turn of the four games whose play reply or reflection brought a
goal or side goal into a list (23 turns), then, to reach 30, play turns whose reply re-sent an unchanged
list, shared between the games by how many such turns each has and spread evenly over them (7).

| id | game | turn | prompt | kind | goals the model sent there (logged) |
| --- | --- | --- | --- | --- | --- |
| c01 | g1 | 1 | play | new | Explore the house, Leave Pallet Town; side: Read the sign |
| c02 | g1 | 5 | reflection | new | Go to Professor Oak's house |
| c03 | g1 | 58 | reflection | new | Talk to the woman at (5,15), the fat man at (14,17), Read the signs at (9,11), (4,7) |
| c04 | g1 | 69 | play | new | Go to Professor Oak's house (back from set aside) |
| c05 | g1 | 76 | play | new | side: Look at the sign at (5,14) |
| c06 | g1 | 124 | play | resend | Go to Professor Oak's house |
| c07 | g1 | 170 | reflection | new | Check the signs and red devices in Pallet Town; side: red devices (5,1), (4,1), sign (7,1) |
| c08 | g1 | 246 | play | resend | the same two goals, tags copied |
| c09 | g2 | 1 | play | new | Explore the house, Leave Pallet Town |
| c10 | g2 | 57 | reflection | new | side: signs (7,1), (6,1), Talk to the person in Pallet Town, Explore the north of Pallet Town |
| c11 | g2 | 92 | play | resend | Explore the house, Leave Pallet Town |
| c12 | g2 | 102 | play | new | Explore the north of Pallet Town |
| c13 | g2 | 103 | play | new | Explore the north of Route 1 |
| c14 | g2 | 121 | play | resend | Explore the north of Route 1 |
| c15 | g2 | 137 | play | new | Find a way to Pallet Town using the ledges |
| c16 | g2 | 142 | reflection | new | Heal Bulbasaur |
| c17 | g2 | 170 | reflection | new | Find a way to heal Bulbasaur |
| c18 | g2 | 183 | reflection | new | side: signs (5,14), (13,7) |
| c19 | g2 | 232 | play | resend | Find a way to heal Bulbasaur |
| c20 | g3 | 1 | play | new | Explore the house, Find a way out of the house; side: Read the sign in the corner |
| c21 | g3 | 4 | reflection | new | Talk to Professor Oak, Get a Pokémon |
| c22 | g3 | 90 | play | resend | the same (the one prompt with thinking on, "medium") |
| c23 | g3 | 91 | reflection | new | Read the signs in Pallet Town |
| c24 | g3 | 116 | play | new | Read the signs in Pallet Town - Professor Oak's Lab |
| c25 | g4 | 1 | play | new | Explore the house, Go outside; side: Read the sign, Check the look-at objects |
| c26 | g4 | 7 | reflection | new | Talk to Professor Oak |
| c27 | g4 | 41 | reflection | new | side: signs (7,1), (6,1), item ball (8,4), red device (5,1) |
| c28 | g4 | 65 | reflection | new | side: Talk to the worker at (2,12) |
| c29 | g4 | 103 | play | new | Explore Pallet Town, Find Professor Oak |
| c30 | g4 | 141 | play | resend | the same |

The logged replies at these 30 prompts carry 102 goal items, of which 52 (51%) have a text step 1 says could
carry a condition. Each prompt is rebuilt exactly as logged (play prompts with their logged frame, upscaled
as the run did; reflection prompts are text only) with one line added to the system part, right after the
`"side_goals"` field (play and reflection prompts both have it):

```
  A goal or side goal may be {"text": "...", "until": C}: it comes off by itself once C holds. C is one of {"in": "PLACE"}, {"at": [x, y], "in": "PLACE"} (on or next to that tile), {"talked": [x, y], "in": "PLACE"} (talked to or checked what is there), {"have": "ITEM"}, {"gone": "ITEM"} (no longer in your bag), {"party": N} (N or more in your party). Use only names the game has shown you. Leave "until" out when none fits.
```

About 107 tokens by the 4-characters rule, more than the design's 80 (the six forms alone are most of it);
`sample` reports the server's count of what it added. No example is given and the goals section of the
prompt is left as logged (the design's "show which goals have none" is not part of this probe). The rules
use generic words only (a test checks that no place or item name of the game is in them).

**The command** (the 12B served on port 8081 as for the games, e.g. `tools/serve_model.py start gemma12q4`;
`configs/bench_12b_choice_notypes.toml` is the config g1 and g3 were played with and has the same model block
as g2 and g4; the tool warns if the model block differs):

```
POKEMON_ROM="/home/orion/Documents/LLM-plays-pokemon/Pokemon Fire Red.gba" \
  .venv/bin/python tools/probe_conditions.py sample configs/bench_12b_choice_notypes.toml --n 5 --out probes/conditions_12b
```

150 requests, seed 0 being each logged call's seed, with its thinking level (off on 29 prompts) and, for a
reflection, the reflection's reply cap (600). At the games' median of 11 s a call (9 to 19 s for 80% of
them), about 30 minutes.
`$POKEMON_ROM` is only read for the item names (to know which items text had named). Results are saved after
each prompt to `OUT/results.json` (every raw reply, the names known per prompt, the prompts sent);
`report OUT/results.json` prints the summary again. `build [--dry-run]` shows the prompts without sending.

What `sample` records per reply: the goals and side goals sent (plain text or `{"text", "until"}`), which
carry `until`, whether each condition is valid against the names known at that turn (`check_condition`:
`unknown_place`, `ambiguous`, `unknown_item`, `bad_tile`, `unknown_form`, ...), and whether it means what the
text says: true when it equals the step-1 condition of the same text (an `at` within a tile, places compared
after resolving short names, a copied `[...]` tag ignored), false when step 1 found none or another, and
None for a text step 1 never saw. **The bar's first half** is printed as "THE BAR": of the goal items whose
text step 1 says could have a condition, the share sent with a valid faithful `until`. Items with new texts
are listed for hand judgement; add their annotations to the goals file (as entries of a pseudo-game, or by
editing `also_ok`) and run `report` again.

## Limits

- 46 goals from one model in four games of one early stretch (Pallet Town and Route 1). The shares can move
  a lot with more games; the 12B's bench trials since Dec 1 hold more goals if more data is wanted.
- `talked` in the replay is the literal design: the tile, not the person. Talks are found from the log
  (text seen in an act, the tile faced afterwards, tiles the feedback names); a script's text in front of a
  tile would count as a talk there. Spot-checked on 11 turns against the feedback: all right.
- Hand judgements are mine and each is one reading: "Find a way out of the house" as `{"in": "Pallet Town"}`,
  "Read the sign" (no tile) as the one sign on screen at (11,1). Every hand condition is in the goals file
  with its reason.
- `finished_turn` for goals with no condition is set only where the log shows it plainly; others ("Explore
  the house") are not counted as finished at all, which flatters the check.
