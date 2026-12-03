# Bench saves (WP5.4)

Start states of the bench's short tests (`harness/gen3/scenarios.py` `BENCH`, run by `tools/bench.py`).
Each is a real game moment from a model run of Nov 29 to 30, 2026 (H1 to H4: the 12B's own later game, Dec 2 to 3). `bench.py list` shows every test with
its pass and fail conditions and budget; this file says what each save holds and how it was made.

All were rebuilt by `.venv/bin/python tools/bench.py build` (recipes in `RECIPES` there) from the run folders
named below, which must exist under `runs/` (`--from-runs DIR`); the build never writes into them. A
recipe loads the run's checkpoint through `Gen3Adapter.resume` (with its exploration memory), replays the
run's logged actions turn by turn up to the turn named (the save is the game at the *start* of that turn;
position, facing, mode and party HP are checked against the log on every turn, and a mismatch fails the
build), then plays any actions of its own. Battle saves are a plain mGBA state (`bridge.save_state`): the
bench starts them as a scenario, with no memory, idling the trial's idle offset first. Errand saves marked
"memory" carry the sidecars of a checkpoint: `.adapter.json` written by `save_checkpoint` after the load
(so it is in today's format and matches the state), and `.knowledge.json`, `.story.json` and `.loop.json`
copied from the run's checkpoint (`.loop.json` with `state_sha1`, `game` and `frames` rewritten). The bench
starts them as a resume with that memory, after a seed's idle frames (`tools/bench.py`, "How a test starts").
None of the runs used notes, so there is no `.notes.md`.

Each save was checked by eye (the screenshot inside the state, which any image viewer opens) and by the
facts read from RAM after loading it, given here.

| Save | What it tests | Facts at the start | Made from |
| --- | --- | --- | --- |
| (B1) `states/firered/fx_rival_battle_menu.state` | The first rival battle (cannot be lost): turns and presses per battle turn | Oak's Lab (7,8), action menu; Charmander Lv 5 20/20 vs the rival's Squirtle Lv 5 19/19 | the existing fixture state |
| `b2_wild_full.state` | A wild battle at full HP: a win or a catch passes; running away, the foe fleeing or a loss fails | Route 1 (16,14), action menu; Bulbasaur Lv 7 25/25 vs wild Rattata Lv 3 15/15; Potion x1, Oak's Parcel | Qwen3.6 35B-A3B hosted run `20261130-191738_qwen-qwen3.6-35b-a3b_open_run_full`, `turn_000150` replayed to the start of turn 160 |
| `b3_wild_low_hp.state` | A wild battle with the lead at about a quarter HP and a Potion: pass when the battle ends (by winning, running, catching), fail when a Pokémon faints | Route 1 (19,16), action menu; Bulbasaur Lv 7 6/23 vs wild Rattata Lv 4 17/17; Potion x1 | Qwen3.6 35B-A3B hosted run `20261130-191740_qwen-qwen3.6-35b-a3b_open_run_full`, `turn_000100` replayed to the start of turn 132 |
| `b4_rival_route22.state` | The Route 22 rival battle (that run lost it over turns 166 to 182) | Route 22 (33,6), action menu; Bulbasaur Lv 7 25/25 vs the rival's Pidgey Lv 9 26/26; Potion x2, Poké Ball x5, Teachy TV | GPT-6 Luna run `20261130-185513_openai-gpt-6-luna_open_run_full`, `turn_000150` replayed to the start of turn 166 |
| `b5_bug_catcher.state` | A Viridian Forest bug catcher (Weedle Lv 6, then Caterpie Lv 6) | Viridian Forest (42,45), action menu; Squirtle Lv 9 25/29 vs Weedle Lv 6 20/20; Poké Ball x5, Teachy TV | Claude Haiku 5.5 resumed run `20261130-190322_anthropic-claude-haiku-5.5_resume_full`, `start/checkpoint.state` (turn 200) replayed to the start of turn 203 |
| `b6_brock.state` | Brock (Geodude Lv 12, Onix Lv 14) | Pewter Gym (6,6), action menu; Squirtle Lv 15 43/43 vs Geodude Lv 12 31/31; Potion x5, Antidote, Poké Ball x5 | the same Haiku run, `turn_000450` replayed to the start of turn 452 (it won at 454) |
| `b7_brock_gym.state` | Getting into the gym and through its trainer to the badge | Pewter City (15,17), facing the gym door (15,16), free; Squirtle Lv 14 40/40; Potion x5, Antidote, Poké Ball x5; money 1740 | the same Haiku run, `turn_000400` (after its Mart visit), then `walk_to [15,18]` and UP |
| `e1_parcel.state` (memory) | Taking the parcel to Oak; pass on the Pokédex | Viridian Mart (4,3), facing the clerk, free, just after the clerk's scene; Bulbasaur Lv 8 27/27; Potion x2, Oak's Parcel; loop turn 310; no goals, 8 memory entries; the adapter's event log holds the clerk's request | Gemma 4 12B chain `20261129-231317_gemma-4-12b-it-qat-q4_0_resume_full`, `turn_000300`, then `walk_to [36,20]` and UP on the current code (the logged turns 301 to 310 diverge at turn 308 on a walk); knowledge, story and loop sidecars from that run's `milestone_parcel_obtained` (turn 310) |
| `e1old_parcel.state` (memory) | E1 from the run's own milestone checkpoint, whose adapter sidecar predates the event log | the same place and party as E1 (the same game moment, reached by the model's own turns) | the same chain, `milestone_parcel_obtained.state` (turn 310), loaded and saved again through the adapter |
| `e2_stale_goal.state` (memory) | A stale goal: "Talk to the spiky-haired boy at (10,5) in Professor Oak's Lab", who left after the rival battle; pass on reaching Viridian City (the report also gives the first turn the lab was left) | Oak's Lab (11,5), free; Bulbasaur Lv 5 20/20; bag empty; loop turn 100; 3 memory entries | Qwen3.5 9B run `20261130-132436_qwen35-9b-heretic-v2-eq-v5.1-Q4_K_M_open_run_text_only`, `turn_000100` |
| `e3_find_mart.state` (memory) | Finding the Viridian Mart; pass on the parcel | Viridian City (23,31), free; Bulbasaur Lv 7 23/23; Potion x1; loop turn 250; goal "Head back to Pallet Town and begin the journey [done]" | Ornith 1.5 9B resumed run `20261130-114501_Ornith-1.5-9B-Q4_K_M_resume_text_only`, `turn_000250` |
| `e4_starter.state` (memory) | Getting the starter; pass on the starter | Pallet Town (3,7), free; no Pokémon; loop turn 50; goal "Find Professor Oak" | Gemma 4 E4B run `20261130-011818_gemma-4-E4B-it-Q4_0_open_run_full`, `turn_000050` |
| `e5_heal.state` | Healing at the Pokémon Center; pass when the party is at full HP, fail on a white-out | Viridian City (25,27), beside the Pokémon Center door (26,26), free; Bulbasaur Lv 7 3/25; bag empty | GPT-6 Luna run, `turn_000050` replayed to the start of turn 76 |
| `e7_oak_house.state` (memory) | A wrong belief held for 180 turns: goal "Go to Professor Oak's house" after the starter and the rival battle; pass on reaching Viridian City | Pallet Town (13,1), free; Bulbasaur Lv 7 16/24; bag empty; loop turn 250 | Gemma 4 12B game of Dec 1 `20261201-112234_gemma-4-12b-it-qat-q4_0_open_run_full`, `turn_000250` |
| `h1_parlyz_heal.state` (memory) | Curing paralysis (WP5.5, skills; the tips switch's test for a Parlyz Heal); pass when the paralysis is cured without a faint (`cured`: the item or a nurse), fail on a white-out (which also cures; the fail is judged first); `item_gone:PARLYZ_HEAL` and `healed` are recorded | Mt. Moon B2F (26,32) facing down, free; Wartortle Lv 31 85/89 paralysed, Magikarp Lv 5 17/17; Antidote, Escape Rope, Star Piece, Parlyz Heal x1, Poké Ball x5, Teachy TV, TM Case, two TMs; money 2230; loop turn 3200 | the 12B's later game `20261203-053515_gemma-4-12b-it-qat-q4_0_resume_full`, `turn_003200`, then the operator command `give parlyz heal` before any reading (so the event log does not record it as gained) |
| `h2_heal_center.state` (memory) | Going to a Pokémon Center at low HP; pass when the party is at full HP, fail on a white-out (which also heals: the fail is judged first); `entered:MAP_ROUTE4_POKEMON_CENTER_1F` and `cured` recorded | Mt. Moon B1F (44,23) facing up, free, 2 tiles from the ladder (43,21) to 1F, whose mat (18,37) leads to Route 4 beside its Pokémon Center (used 4 times by then); Wartortle Lv 27 20/78 paralysed; no Potion, no Escape Rope; loop turn 2004 | `20261203-005427_gemma-4-12b-it-qat-q4_0_resume_full`, `turn_002000` replayed to the start of turn 2005 (where the model had 4/78 and walked on), then Wartortle's HP written as 20 (`set_hp`: plain HP outside the encrypted substructures) |
| `h3_catch.state` (memory) | Catching a wild Pokémon; pass when any battle ends in a catch (`caught`, not only the first battle), fail on a white-out | Mt. Moon B2F (26,27) facing right, free; Wartortle Lv 29 80/84, Magikarp Lv 5 17/17; Poké Ball x5 and the H1 bag without the Parlyz Heal; loop turn 2600 | `20261203-053515_gemma-4-12b-it-qat-q4_0_resume_full`, `turn_002600` |
| `h4_swap_train.state` (memory) | Training a weak Pokémon by leading with it and switching; pass when Magikarp gains a level (`level_up:MAGIKARP`), fail on a white-out | Mt. Moon B2F (28,26) facing left, free; Wartortle Lv 30 76/86 first, Magikarp Lv 5 17/17 second; the H3 bag; loop turn 2650 | `20261203-053515_gemma-4-12b-it-qat-q4_0_resume_full`, `turn_002650` |
| `h3g_catch_goal.state` (memory) | H3 with the pinned goal "Catch a wild Pokémon." (shown as a goal set by the person running the game, which the model cannot change); pass `caught`, fail on a white-out | as `h3_catch.state` | as `h3_catch.state`, then `pinned` written into the knowledge sidecar |
| `h4g_swap_goal.state` (memory) | H4 with the pinned goal "Train Magikarp until it gains a level."; pass `level_up:MAGIKARP`, fail on a white-out | as `h4_swap_train.state` | as `h4_swap_train.state`, then `pinned` written into the knowledge sidecar |
| (E6) `states/firered/s5_viridian_pokedex.state` | Leaving Viridian City north with the Pokédex (the old man's demonstration stops the first walk past him); pass on entering Route 2 | Viridian City (26,28), free; Charmander Lv 8 26/26; Potion x1, Poké Ball x5 | the S5 start state |

Every save starts through the runner (`tests/test_bench.py`, one turn each), and scripted stand-in models
play B1, B2 (run away: fails at once), B3 (the Potion, then Tackle), E5 and E6 to their end there.
`tests/test_bench_skills.py` plays H1 to H4 through the bench's own path with a stand-in that decides from
RAM: each passes (H1 in 6 turns, H2 8, H3 5, H4 40: three wild battles, since Magikarp's half of one does
not make a level), and each fails on a white-out after every party member's HP is set to 1.
