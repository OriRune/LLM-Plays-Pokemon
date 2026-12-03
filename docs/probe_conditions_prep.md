# Goal conditions: the probe's preparation (Dec 3, 2026)

The design is `docs/design_goal_conditions.md`. Its "Test before building" has three steps. This note gives
the results of the two that need no model (step 1, the count, and step 3, the replay with hand conditions as
an upper bound) and everything step 2 needs. No model was called.

After the first count (six forms) the user approved three more forms the same day; both counts are below.
The nine forms:

| Condition | Met when |
| --- | --- |
| `{"in": "PLACE"}` | the player is in that place |
| `{"left": "PLACE"}` | **new**: the player is in a place other than PLACE and not inside it (Pallet Town's houses count as inside Pallet Town) |
| `{"at": [x, y], "in": "PLACE"}` | the player stands on or next to that tile |
| `{"talked": [x, y], "in": "PLACE"}` | a conversation or reading started at that tile after the write; **new**: when a person or thing stood on the tile at the write, a conversation with them wherever they walk |
| `{"talked": "PERSON", "in": "PLACE"}` | **new**: a conversation with a person the game showed by that name (the exploration memory's label "fat man", the name it quotes, `professor "OAK"`, a speaker label "MOM:", or a name in capitals in text, "PROF. OAK"), wherever they walk, in that place |
| `{"have": "ITEM"}` | the bag holds it |
| `{"gone": "ITEM"}` | the bag no longer holds it |
| `{"party": N}` | the party has at least N Pokémon |
| `{"healed": true}` | **new**: every party member at full HP (a fainted member is not healed; no party is not healed) |

Tool: `tools/probe_conditions.py` (`goals`, `build`, `sample`, `replay [--six] [--tiles-only]`, `report`).
Data: `tools/probe_conditions_goals.json` (every goal and side goal; `condition` is the nine-form annotation,
`condition_six` the first count's). Tests: `tests/test_probe_conditions.py` (25 on the logic, 3 on the real
logs, skipped without `runs/`; the last pins the replay numbers below).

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

## The two bars for main goals

| | six forms (first count) | nine forms |
| --- | --- | --- |
| goals with a valid faithful condition | 8 of 26 (31%) | **15 of 26 (58%)** |
| the same, weighted by prompts shown | 240 of 1,452 (17%) | **786 of 1,452 (54%)** |
| goal-turns under a finished goal removed by the check | 263 to 218 (17%) | **263 to 0 (100%)** |
| prompts whose first goal was finished, removed | 170 to 161 (5%) | **170 to 0 (100%)** |

The second bar's 100% is by construction and says less than it seems: a goal counts as "finished" only when
a hand condition or a hand finish turn says when, and with nine forms every goal that has a hand finish turn
now also has a condition. **666 of the 1,452 goal-turns (46%) are under goals with no condition at all**, so
the replay cannot count them as finished or not: "Go to Professor Oak's house" (284), "Check the signs and red
devices in Pallet Town" (130), the four "Explore the house" (112), "Explore Pallet Town" (47), "Read the signs
in ..." (59), "Explore the north of ..." (34). The first count's 17% and 5% were low for a different reason:
the goals that were finished had no form (healing, Oak, leaving).

## Step 1: the count

**There are not about 150 goals but 46**: 26 goals and 20 side goals, 34 distinct texts, written on 23
turns (11 play replies, 12 reflections). The 12B writes goals rarely and keeps them long. The design's
estimate was about three times too high, so every share below has wide error bars.

Each entry was judged by hand: `condition` is a condition that means what the text says, with names the game
had shown by the write (checked by `check_hand`: all 33 nine-form and 25 six-form conditions are valid at
their write); `form` is the kind that would fit if the names were known; `reason` says why when there is
none; `names_known` says where a name in a new condition was first shown. Names known at a write
(`known_names`): places entered up to then (full labels, plus the town part of a label, so "Pallet Town" is
known in the bedroom), places an exit line said it leads to, items held, item names found in text shown,
and person names as in the table above. In these games an exit's destination is named only once it has been
used, so "Route 1" is unknown until the player first stands in it (turns 107, 90, never, 132).

| | entries | valid faithful condition, six / nine | a form fits (names aside), six / nine | weighted by prompts shown, six / nine |
| --- | --- | --- | --- | --- |
| all | 46 | 25 (54%) / **33 (72%)** | 31 (67%) / 34 (74%) | 1,520 (50%) / **2,309 (75%)** of 3,060 |
| goals | 26 | 8 (31%) / **15 (58%)** | 13 (50%) / 16 (62%) | 240 (17%) / **786 (54%)** of 1,452 |
| side goals | 20 | 17 (85%) / **18 (90%)** | 18 (90%) / 18 (90%) | 1,280 (80%) / **1,523 (95%)** of 1,608 |

Kinds used (nine forms): `talked` at a tile 21, `talked` a person 4, `in` 3, `left` 2, `healed` 2,
`party` 1; `at`, `have` and `gone` none (the bag held a Potion in one game, and no goal named an item).

The eight entries the new forms gained:

| entry | nine-form condition | names known from |
| --- | --- | --- |
| g1, g2 "Leave Pallet Town" (turn 1) | `{"left": "Pallet Town"}` | the location label, turn 1 |
| g2 "Heal Bulbasaur" (142), "Find a way to heal Bulbasaur" (170) | `{"healed": true}` | (no name) |
| g3 "Talk to Professor Oak" (4), g4 the same (7) | `{"talked": "PROF. OAK", "in": "Pallet Town"}` | Mom's text, turns 3 and 7 |
| g4 "Find Professor Oak" (103) | `{"talked": "PROF. OAK", "in": "Pallet Town"}` | Mom's and the aide's text |
| g2 side "Talk to the person in Pallet Town" (57) | `{"talked": "woman", "in": "Pallet Town"}` | town's people list, turn 52 |

Three are readings, said in their `reason`: the Oak goals name no place, and the form needs one (Pallet Town
is where Mom said he was, and where his scene starts; a model might as well write the lab, where he is not
until the scene); "Find" is taken as meeting him; "the person" is the woman because the notice of that turn
said Pallet Town had one person not talked to. Before his scene Oak has no speaker label and is in no list,
so `"PROF. OAK"` is known only from text, and it is matched to the speaker label "OAK" by its last word.

The 13 entries still without a condition: exploring has no end state (8: "Explore the house" in all four
games, "Explore the north of Pallet Town" twice, "Explore the north of Route 1", "Explore Pallet Town");
several things in one goal (4: "Check the signs and red devices in Pallet Town", "Read the signs in Pallet
Town", "Read the signs in Pallet Town - Professor Oak's Lab", "Check the look-at objects"); a place never
named (1: "Go to Professor Oak's house"; "PROF. OAK" was a known name from turn 5, but the goal is a place).

## Step 3: the replay (an upper bound)

`replay` takes each hand condition and finds the first observation at which it held after the write; with the
check the goal would come off before that prompt.

- State conditions (`in`, `left`, `at`, `have`, `gone`, `party`, `healed`) from each turn's facts.
- `talked` at a tile: a reading at that tile (the tile faced when an act with text ended, or a tile the
  feedback names as read or walked next to), or, when the explored text's list at the write (or, when the
  list of the nearest few leaves them out, the notice's "the worker at (2,12)") shows a person or thing on that
  tile, that one's "talked to" or "checked" count rising, followed from list to list by label and nearest tile.
- `talked` a person: the count of any person whose label or quoted name matches rising in that place, or an
  act in that place (where it began or ended) with a box under that speaker label ("OAK: Hey! Wait!").

For goals the check would not take off, a hand `finished_turn` is set where the log shows clearly when the
goal was done. Every one of the eight such turns from the first count (Bulbasaur at full HP, the first step
into Route 1, Oak's scene, a walking person first marked "talked to") is now found by the nine-form check on
exactly the same turn (a test pins this).

"Goal-turns" counts each prompt once per finished goal it shows.

| | without the check | six forms, tile only (first count) | six forms, tiles follow the person | nine forms |
| --- | --- | --- | --- | --- |
| goal-turns under a finished goal, all | 1,313 | 413 (69% removed) | 331 (75%) | **0 (100%)** |
| of them goals | 263 | 218 (17%) | 214 (19%) | **0** |
| of them side goals | 1,050 | 195 (81%) | 117 (89%) | **0** |
| prompts whose first goal was finished | 170 | 161 (5%) | 161 (5%) | **0** |

- 23 of the 33 nine-form conditions held before the model took the goal off; 6 never held while or after it
  was shown (the sign at (4,7) twice: read on the very turn the goal was written; the sign in the corner and
  "Get a Pokémon" in g3; the bedroom sign in g4; "Talk to Professor Oak" in g3, whose game never reached
  Oak's scene).
- 3 held on the first observation after the write: the bedroom sign (the writing reply also read it), and
  both healing goals: **Bulbasaur was already at full HP when the reflections wrote "Heal Bulbasaur" (turn
  142) and "Find a way to heal Bulbasaur" (turn 170)**, the second then held for 130 prompts. With the check
  the model is told at once ("Done: ...").
- The biggest single gains: "Find a way to heal Bulbasaur" (130 goal-turns), "Talk to the person in Pallet
  Town" (117), the worker (78), "Find Professor Oak" (42), "Leave Pallet Town" in g2 (14 turns on Route 1
  with it listed).
- Refused at the write (unknown place): still **1**, "Go to Professor Oak's house" (g1 turn 5, 284 prompts).
  Under the user's decision 2 the goal stays as free text with a note, so the replay cannot say how many of
  the 284 turns that saves. It is the largest single block of the uncovered 666.

So the second bar is met for main goals, but only over the half of the goal-turns the hand conditions can
see; the other half are exploring, bundled or unknown-place goals that no form here covers. Step 2 can only
lower these numbers.

## Step 2: the 30 prompts

**Chosen before any sampling** (`choose_turns`, frozen as `CHOSEN`; `build` and `sample` refuse to run if the
rule no longer gives the same list): every turn of the four games whose play reply or reflection brought a
goal or side goal into a list (23 turns), then, to reach 30, play turns whose reply re-sent an unchanged
list, shared between the games by how many such turns each has and spread evenly over them (7). The new
forms change nothing in this choice (it depends only on which turns wrote goals), so the list is unchanged.
What changes is how many logged goal items could carry a condition: of the 102 goal items in the logged
replies at these 30 prompts, **78** have a text step 1 says could (52 with six forms).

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

Each prompt is rebuilt exactly as logged (play prompts with their logged frame, upscaled as the run did;
reflection prompts are text only) with one line added to the system part, right after the `"side_goals"`
field (play and reflection prompts both have it). The nine-form line (`RULES_TEXT`), sent by `sample`:

```
  A goal or side goal may be {"text": "...", "until": C}: it comes off by itself once C holds. C is one of {"in": "PLACE"}, {"left": "PLACE"} (you are out of it), {"at": [x, y], "in": "PLACE"} (on or next to that tile), {"talked": [x, y], "in": "PLACE"} (talked to or checked what is there), {"talked": "PERSON", "in": "PLACE"} (talked to them, wherever they walk), {"have": "ITEM"}, {"gone": "ITEM"} (no longer in your bag), {"party": N} (N or more in your party), {"healed": true} (your whole party at full HP). Use only names the game has shown you. Leave "until" out when none fits.
```

586 characters, 104 words, about 147 tokens by the 4-characters rule (the six-form line, kept as
`RULES_TEXT_SIX`, was 425 characters, 79 words, about 107 tokens); the design said about 80. `sample` reports
the server's count of what it added. No example is given and the goals section of the prompt is left as
logged (the design's "show which goals have none" is not part of this probe). The rules use generic words
only (a test checks that no place or item name of the game is in them).

**The command** (the 12B served on port 8081 as for the games, e.g. `tools/serve_model.py start gemma12q4`;
`configs/bench_12b_choice_notypes.toml` is the config g1 and g3 were played with and has the same model block
as g2 and g4; the tool warns if the model block differs):

```
POKEMON_ROM="/home/orion/Documents/LLM-plays-pokemon/Pokemon Fire Red.gba" \
  .venv/bin/python tools/probe_conditions.py sample configs/bench_12b_choice_notypes.toml --n 5 --out probes/conditions_12b
```

150 requests, seed 0 being each logged call's seed, with its thinking level (off on 29 prompts) and, for a
reflection, the reflection's reply cap (600). At the games' median of 11 s a call (9 to 19 s for 80% of
them), about 30 minutes. The longer rules line may make some replies longer; truncations are counted.
`$POKEMON_ROM` is only read for the item names (to know which items text had named). Results are saved after
each prompt to `OUT/results.json` (every raw reply, the names known per prompt, the prompts sent);
`report OUT/results.json` prints the summary again. `build [--dry-run]` shows the prompts without sending.

What `sample` records per reply: the goals and side goals sent (plain text or `{"text", "until"}`), which
carry `until`, whether each condition is valid against the names known at that turn (`check_condition`:
`unknown_place`, `unknown_person`, `ambiguous`, `unknown_item`, `bad_tile`, `bad_value`, `unknown_form`,
...), and whether it means what the text says: true when it equals the step-1 condition of the same text or
one of its `also_ok` (an `at` within a tile; places compared after resolving short names; persons by
`name_matches`, so "OAK" and "PROF. OAK" agree; the woman's and the fat man's tile goals also accept their
label; a copied `[...]` tag ignored), false when step 1 found none or another, and None for a text step 1
never saw. **The first bar** is printed as "THE BAR": of the goal items whose text step 1 says could have a
condition, the share sent with a valid faithful `until`. Items with new texts are listed for hand judgement;
add their annotations to the goals file (as entries of a pseudo-game, or by editing `also_ok`) and run
`report` again.

## Limits

- 46 goals from one model in four games of one early stretch (Pallet Town and Route 1). The shares can move
  a lot with more games; the 12B's bench trials since Dec 1 hold more goals if more data is wanted.
- People are followed through the explored text's list, which names only the nearest six of a place and only
  while the player is there; a talk just before leaving is seen on the next visit. Two people with the same
  label (the lab's two scientists) are told apart only by nearest tile, and a name condition takes either.
  Talks at a tile are found from the log (text seen in an act, the tile faced afterwards, tiles the feedback
  names); a script's text in front of a tile would count as a talk there. Spot-checked on 11 turns: all right.
- A speaker label counts as a conversation with that person even when a script started it (Oak walks up to
  the player); the harness's own talk signal does not mark those (AGENTS.md, people met), so a built
  `talked` on a person would need speaker labels too to match this replay.
- Person names known include every run of capitals in text shown ("PALLET TOWN" too). That is lax, and only
  matters for judging the model's names in step 2.
- Hand judgements are mine and each is one reading; the three new readings are named above. Every hand
  condition is in the goals file with its reason.
- Goals with no condition are not counted as finished at all (666 goal-turns of goals proper), which
  flatters the check; the nine-form 100% is over the other half.
