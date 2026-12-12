# What helped

Each item: the switch (its config name), what was measured, the numbers, the caveats. A "bar" is a pass threshold written down before the trials. Most results come from one or two models.

## Menu entries picked by name (`menu_choice`)

**What.** The model replies `{"choose": "FIGHT"}`; the harness moves the cursor and presses A only when a fresh reading shows the cursor there. Chains such as BAG, POTION, USE run in one turn (WP7.29, WP7.32).

**Measured.** Gemma 4 12B, ten seeds (summary_2026-12-01.md):

| Test | Buttons | Names | Names, no move types |
| --- | --- | --- | --- |
| B3: wild battle at low HP, Potion in the bag | 5/10 | 10/10 | 10/10 |
| B5: the Viridian Forest bug catcher | 2/10 | 10/10 | 10/10 |

The tests were chosen on seeds 1 to 3, so the fair count is the seven later seeds: B5 2/7 against 7/7 (p = 0.02), B3 4/7 against 7/7 (p = 0.19). In the button losses read, the model meant the right move and pressed the wrong keys.

**Caveats.** Two text-only 9B models did not gain (together B3 10/20 and 8/20, B5 11/20 and 12/20), but without the screenshot this is not a clean comparison. In two whole 12B games milestones did not differ: the goal, not the menus, stopped them. On by default in `full` and `text_only` since Dec 1.

## The record of the player's own catches (`battle_record`)

**What.** In a wild battle under a catch goal, a tally graded from RAM ("Your last 5 wild battles while trying to catch: 0 caught; 5 times the foe fainted from your own move") and the last catch (WP8.45).

**Measured.**
- Replay probe, hosted Qwen 4 (WP6.10b, pre-registered): intent to throw a ball on low-HP turns 24% → 50% with the tally (p 0.004), 61% with the last catch (p < 0.001). Weak confirmation: 14 of its 18 turns were those the rule was designed on. Balls actually thrown in the replayed act moved only 0 to 4%.
- Catch bench R1 to R3 (three Route 25 saves of a real game, budget 60), local Qwen 4, seeds 1 to 3: base 3/9, `battle_record` 8/9 as scored, 9/9 in fact (one catch scored late, since fixed); one-sided Fisher about 0.01 (WP2.25).
- Confirmatory, seeds 4 to 6, bar +3 passes: base 2/9, with it 8/9. Bar met (WP8.51).

**Mechanism** (all 27 first-bench trials read): balls thrown in 16 of 40 battles against 5 of 51; FIGHT-and-move openings 38% against 78%; two or three passes quote the line. More balls thrown, some lucky at 54 to 100% foe HP, not better skill (WP2.25).

**Caveats.** In 200 turns of the long game it was right and never cited. On by default since Dec 7.

## A line tying goal 1 to something reachable (`goal_tie`)

**What.** One line for the first goal: a remembered tile with its step count, a place with the `go_to` that reaches it, the nearest tall grass for a catch goal once the game's text has said Pokémon live there, or the nearest Pokémon Center for a heal goal (WP8.46).

**Measured.** Replay probe (WP6.11): toward goal 1 57% → 69% (p 0.02), short of its 20-point bar; the model walked to the named tile in 14 of 75 replies against 0. Paired bench from starts where grass was not underfoot, local Qwen 4 (WP5.7, WP5.8; night notes Dec 7 to 9):

| Stage | Pass | Without | With | Result |
| --- | --- | --- | --- | --- |
| A1 | reach tall grass in 5 turns | 16/42 | 29/42 | +31 points, p < 0.0001; bar (+25) met |
| A2 | catch within 60 turns | 11/21 | 15/21 | +19 points, p 0.12; bar (+20) not met |
| A2b | the same, six more seeds | 20/42 | 29/42 | +21.4 points, p 0.0049; bar met |
| A2 + A2b | pooled, alpha 0.025 | 31/63 | 44/63 | +20.6 points, p 0.0014 |

**Caveats.** Where the player already stood in grass it was 5/9 against 3/9 and never cited (WP2.25). In A2b, two of the seven starts gave 0 or 1 passes in either arm. Opt-in.

## Scoped tips on larger models (`tips`)

**What.** Sentences of game knowledge from the person running the game, shown first, optionally only in named places (WP5.5, WP8.29). A run with tips is its own help level.

**Measured.**
- Hosted Qwen 4, bench M1 (a real game five turns before Mt. Moon, its own memory; pass on entering Cerulean City, budget 250), base against one Mt. Moon route tip, three seeds: M1 0/3 against 3/3, M1C (memory corrected by hand) 1/3 against 3/3, M1F (no memory) 0/3 against 2/3 (AGENTS.md, Dec 5).
- In the long local Qwen 4 game the same tip ended a stall of about 3,600 turns: the model crossed Mt. Moon in 31 turns (WP7.49 to WP7.56; one game).
- Claude Haiku 5.5, cure paralysis (H1): 3/3 with the tip against 1/3 (AGENTS.md, Dec 3).

**Caveats.** Tips worked when they matched a problem the model faced. A tip naming an optional strategy (catch, train a weak member) was not acted on without a goal ([what-did-not-help.md](what-did-not-help.md)). Gemma 4 12B with the Mt. Moon tip passed M1C 1/3, with no 12B base arm to compare.

## Pinned goals with a clear finish line

**What.** Goals the operator sets (`pinned`) that the model cannot change (WP8.12).

**Measured.** Team diversity (night notes, Dec 11 to 12): gpt-6.1-terra from turn 150 of its game, 600 turns an arm, scored by `tools/team_spread.py` as the share of experience going to members other than the starter.

| Arm | Pin | Share, whole run | Share, turns 451-750 |
| --- | --- | --- | --- |
| base 1, 2, 3 | none | 0%, 1.8%, 1.5% | 0%, 1.6%, 0% |
| pin 1 | "within 3 levels of your strongest" (met by one level at 195) | 2.5% | 0% |
| pin 2, 3, 4 | "until it reaches Lv 12" (cleared at 277, 283, 334) | 47.0%, 35.0%, 81.6% | 38.8%, 18.2%, 78.7% |

With a clear bar met, the teammate kept fighting after the pin was cleared, though no model kept a training goal of its own (in pin 4 the lead simply changed).

In battles, with the catch tip shown every turn, local Qwen3.8 Flash Next caught 0/3 without the pin and 3/3 with it (WP2.22), Gemma 4 12B 0/3 and 2/3 (goals night, Dec 4 to 5); hosted Qwen3.8 Flash caught 6 of 6 with the pin (WP5.5).

**Caveats.** Pins outlive their use: see the coach below.

## The ladder's "worded" question (`goal_ladder`)

**What.** At a stall, short closed questions about one old goal (done? blocked? a step missing? worded wrong?), each a small call (WP8.18).

**Measured.** E7 (the 12B's save holding "Go to Professor Oak's house" for 180 turns; pass on reaching Viridian City), Gemma 4 12B, six seeds: base 0/6, ladder 2/6 (p about 0.45). Turns on Route 1: base 0, 0, 0, 6, 2, 0; ladder 26, 38, 21, 32, 31, 63 (goals_2026-12-02_night.md). In all three ladder trials read, the model reworded the goal to "Professor Oak's Lab", a real place it could visit and let go.

**Caveats.** Not significant. In a 1,006-turn whole game the ladder parked the right goals and the model played about 150 turns with none: "not for whole games as it is" (goals_2026-12-02_night.md).

## Telling the truth

Some of the largest changes came from fixing what the harness said:
- Exits named only "leads to B1F": Qwen 4 took the same dead-end stairs 46 times until exits named the part they lead to (WP7.49).
- Map parts that ignored a standing tree made the only way south read "no way found from here"; after the fix the long game went through it to Route 5 (WP7.55).
- Spinning floors drawn as open ground cost gpt-6.2-sol 40 turns; afterwards Sol and Terra crossed the maze in one 59-step walk (WP7.60, morning summary Dec 8).
- After the Fly map was read, gpt-6.2-astra's choose by place name flew right 5 times out of 5 (WP2.28, handoff_2026-12-08.md).

From three replay probes: "what has moved them: truth fixes, hints, a scoped route tip, a pinned goal at a battle's start" (WP6.6 to WP6.8).

## The exploration target line (`explore_target`, strong help)

**What.** One line naming where something is left to find (an unused way out, an unseen side, unwalked ground) as a tile with a step count (WP7.13, WP7.17).

**Measured.** A scripted walker following only the line reaches Oak in 3 acts and Route 1 after the starter in 4 (WP7.17). The 12B's best game had it (one game). But models follow it on 1 to 25% of the turns it is shown (AGENTS.md, Nov 30), about 34% for hosted models' first 200 turns (plan_2026-11-30_unattended.md), 3% in the 12B's 3,083-turn game (Dec 3).

## A coach model (`tools/coach.py`)

**What.** gpt-6.2-sol reads the game every 200 turns, at escalations and 150-turn stalls, and sends hints and pins through the operator queue. A coached game is assisted.

**Measured, no control** (coached night Dec 9 to 10, gpt-6-luna and local Qwen 4; night notes): game-knowledge hints mostly worked within the coach's expected turns (Fly to Pallet Town in 37 turns, Cinnabar in 10). Pins kept after their step was done, or wrong, sent the player back for 160 to 670 turns five times. In the team test the coach arm raised the second member 3 levels against 0 in base.

## The screenshot and the map style

- Blacking out the screenshot cost Gemma 4 12B 15 points of acceptable actions on productive turns (p 0.03) and changed the action list on 40% of pairs (WP6.3). With picture and text in conflict it followed the picture 40% of the time (probe_vision_gemma12q4.txt).
- Map reading, Gemma 4 12B, 423 questions per style: "rays" 92%, "compass" 85%, "spans" 84%, "sparse" 80%, "grid" (the default) 73%, "cells" 70% (results_2026-11-30.md).
