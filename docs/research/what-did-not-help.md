# What did not help

Built or probed and not shown to help. "Not shown" is not "shown not to help": several samples were small. The "why" is the part most worth reusing.

## More descriptive memory text

**Tried.** Three replay probes on hosted Qwen 4 (WP6.6 to WP6.8): logged turns of the long Qwen 4 game rebuilt byte for byte, then changed, three samples an arm, on 75 stall, 50 battle and 25 other turns. Arms: no memory entries (about 2,150 tokens fewer), the model's reasoning from its last 3 turns, a ledger of what it learned (`game_knowledge`, about 390 tokens), recaps of earlier play (`recap`, about 330 tokens).

**Result.** No measure reached its 15-point bar in any stratum. On stall turns, replies aiming at something not tried in 50 turns: 50% as logged, 49% with no entries, 44% with the ledger, 50% with recaps; new ground 3 to 4% everywhere.

**Why.** The model read the recaps and repeated them ("I've been going back and forth between Cerulean middle and Route 4 for hundreds of turns... Let me try going to Route 4"), then did the same thing. 92% of entries shown on stall turns were over 1,000 turns old (night notes, Dec 6). Passive lines under the 12B's goals (ages, tags, goal notes) changed nothing measurable either (Goals review, Dec 4).

**Also.** A bundle of five memory switches against base, hosted Qwen 4: V1 0/3 and 0/3, C1 3/3 and 3/3; on retreat turns 42% and 42% aiming back (bar +20); local M2 3/3 against 2/3, too small to read (night notes Dec 7 to 8, WP8.50).

## A points score (probe)

**Tried.** 28 logged Gemma 4 12B turns (12 stalls, 8 productive, 8 menu choices), five versions of each prompt (as logged; a list of recent events; a score with table, total and last reward; the score without penalties; screenshot black), 5 samples, 700 replies played from the saved state (WP6.3).

**Result.** Bar fixed before: on stalls the score beats the event list by 15 points on new ground or moving toward the target. Score minus list: -7 points on new ground, -3 toward the target. No reply mentioned the score. Adding any section lowered new ground against the prompt as logged.

**Why.** One more passive section; the model did not plan against it.

## A longer turn history (10 against 50)

**Tried.** Bench E7, local Qwen3.8 Flash Next, three seeds; then a count over about 8,000 non-battle turns of several models' logs (AGENTS.md, Dec 4).

**Result.** All six trials passed (68, 39, 44 turns against 27, 22, 39); in five of six the model dropped the stalling goal within 5 turns, before the prompts even differed. No reply cited a turn older than 10. Failed actions repeated from 11 to 50 turns back came 0 to 3.1 times per 100 turns.

**Why.** E7 does not stall this model, and the missing information is rarely more than 10 turns old. A fair test needs a stall lasting well past 10 turns. History stayed at 10.

## A closed choice of a new goal (`goal_menu`)

**Tried.** At a stall, one call: keep the goal, take one of up to 3 goals made only from texts the prompt showed, or write one (WP8.28). Its probe met the bar: Gemma 4 12B and Qwen 4 picked something other than keep in 81% and 96% of valid picks (WP8.27).

**Result in play.** Hosted Qwen 4, M1, M1C, M1F, five seeds: menu 0/15, base 1/15. 76 offers: keep 40, a candidate 33, own 2; a reader judged 3 picks helpful, 19 neutral, 13 harmful (night notes, Dec 6).

**Why.** Candidates are only as true as their texts: 35 of 65 target candidates were a locked gym door the harness wrongly called unused (fixed, WP7.53). In the long game, of 13 picks one clearly helped and two hurt, both after a fault had erased what the game had blocked (WP7.54).

## Machine-checkable goal conditions

**Tried.** Let the model add an `until` to each goal in one of nine forms (`{"in": PLACE}`, `{"gone": ITEM}`, `{"talked": PERSON}`, ...) the harness can check (design_goal_conditions.md).

**Result.** Gemma 4 12B: of 268 goal items, 25 valid and 0 valid and faithful; 42 used a bare word instead of a form. Hosted Qwen 4: 8% valid and faithful, 26% with one worked example. Bar of half; not built (AGENTS.md, Dec 3 and 5).

**Why.** Small models do not write a correct structured condition beside a free goal, and 46% of the 12B's goal-turns were under goals no condition fits ("explore", several goals in one, an "Oak's house" the game does not have).

## Skill cues at the battle menu (probe)

**Tried.** 30 battle-menu turns of the 12B's later game, rebuilt six ways (as logged, a catch tip, a state line, state plus a shown example, a pinned goal, all together), 5 samples, Gemma 4 12B and Qwen 4 (WP6.5).

**Result.** Bar (state or example 25 points over logged on low-HP turns) not met. The 12B threw no ball in 900 replies ("I will use Bite again to finish the battle." at a foe at 10% with the goal pinned). Qwen 4 threw only with the tip (9/150) or everything (15/150), all 15 at full foe HP.

**Why.** Information about catching did not trigger catching; a goal at the battle's start did, and so did the model's own failure tally (`battle_record`).

## Standing tips with no goal

**Result.** On the skills tests, a standing tip with no goal was acted on in 1 of 15 catch trials over five models (Goals review, Dec 4); local Qwen3.8 Flash Next never mentioned Magikarp in 360 turns of the swap-training test with the tip shown (WP2.22). Team diversity: gpt-6.1-terra with a training tip on 300 of 300 turns gave the teammate 0 battle turns; gpt-6-luna's teammates gained 0 levels (night notes, Dec 11).

**Why.** Models follow their own goals and read a tip as background. Tips that named a problem the model already faced did work, on larger models.

## Reviewing every goal (`goal_review`)

**Tried.** Each reflection must keep, finish or drop every goal with a reason; after 3 keeps without progress a keep needs a new plan, or the harness sets the goal aside (WP8.17).

**Result.** E2, Gemma 4 12B: 1/2 against 0/2; the limit fired in none of 12 reviews. On six rebuilt prompts the 12B kept every goal under "plan"; under "drop" it called 5 of 7 goals "done" though they were not (AGENTS.md, Dec 1).

**Why.** Asked to justify a goal, the model keeps it; forced to drop it, it misreports it as finished.

## Hiding a stalled goal (probe)

Hiding goal 1 and its echoes on 30 stall turns made things worse: aiming at something untried fell from 42% to 28% (p 0.012), and the model retreated to places already tried (WP6.9). The goal slot holds the model to local, new actions; parking a goal without a better one is ruled out.

## Other decision lines (probes)

| Switch | Adds | Result |
| --- | --- | --- |
| `said_vs_pressed` | "Last turn you said WATER GUN; the press chose TACKLE." | Local Qwen 4, 207 battles: named move pressed 11.3% → 11.6% (95% -2.1 to +2.7 points); unusable picks +1.3 points. The reasoning named the move more, the presses did not follow (night notes, Dec 8) |
| `matchup_record` | Effect messages after each move's earlier uses on this foe | Hosted Qwen 4, 333 calls: +5.7 points (p 0.105); bar +10 at p < 0.05 not met (WP8.52, morning summary Dec 8) |
| `catch_facts` | Party size, where the last catch went | Not run: 0 usable battles under the strict rule (WP5.10) |

## Help that walks for the model, gated

- `explore_action` (walk to the target, offered only after a stall notice): E7, Gemma 4 12B, 1/3 against 0/3. It took the offer in 8 or 9 of 12 to 14 windows a trial, but after 16 of 25 walks it walked back, often the next turn, because its goal was still in town (WP7.33, Dec 2 audit). Walking the model somewhere does not change its goal.
- `claim_test` (walk to test a "blocked" claim): M2 3/3 against 1/3, but the offer was sent 0 times; not credited (WP8.50).
- `journey` (a `go_to` trip carried through interruptions): M2 2/3 against base 2/3 (WP8.47).

## Bundles

`asked_line` (the newest request the game made, in its words), `event_log` (moments the game state changed) and `goal_check` (what is at a goal's coordinates now), together: errand E1 0/3 against 0/3. In the first hosted runs with `event_log` and `goal_check`, 17 of 17 goal notes were true and no reasoning quoted a note or the log (plan_2026-11-30_unattended.md). Bundled arms say nothing about any one switch (summary_2026-12-01.md).

## Thinking

- Gemma 4 12B's reflection thinking looped ("Wait, I should check if I should update the goals section...") until caps of 2,000 and 6,000 tokens; without thinking the result was the same, 13 minutes sooner per 190 turns (plan_2026-11-30_unattended.md).
- Hosted Qwen 4 with thinking on every battle call against on demand, ten seeds: B4 6/10 against 8/10, B8 9/10 both; 8 B8 turns were skipped because the model put its reply in the thinking field (night notes, Dec 6).

