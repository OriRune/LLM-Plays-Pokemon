# Models tried

Models ran three ways: **local**, on one machine with a 12 GB consumer GPU, through the Strata server or llama.cpp (`tools/serve_model.py`); **hosted**, through OpenRouter, paid per token from a small prepaid credit; and through a **subscription CLI**, the Codex CLI (`model.backend = "codex_cli"`, WP3.11), one `codex exec` call per turn. The CLI supports no seed or temperature, so those trials do not replay.

## Help levels

| Name | What the model gets |
| --- | --- |
| `pixels_only` | The screenshot and nothing read from RAM. |
| `baseline` | Screenshot, facts read from RAM (place, position, party, money), on-screen text, feedback on its last presses, loop notices, a notepad, plain text advanced for it. |
| `full` / `text_only` | `baseline` plus a text map of the screen and a memory of where it has been; `text_only` has no screenshot. |
| ladder help | The help used for the model ladder of Nov 30: `full` plus a knowledge base (goals and memory entries the model writes), reflections, side goals, place notes, commentary, the pathfinder (`walk_to` a tile, `go_to` a place), `walk_around` (a blocked run of presses is walked around), `thinking_on_demand` (thinking only on notice turns and after an invalid reply), the exploration target line, and the "rays" map style (results_2026-11-30.md). |
| long-game help | Ladder help plus later switches (menu entries by name, `battle_record`, in some games `goal_menu` and scoped tips). Each run's `config.toml` records what it had. |

Milestones in order: `left_house`, `starter_obtained`, `rival_battle_done` (also set by a loss), `reached_viridian_city`, `parcel_obtained`, `pokedex_obtained`, `reached_pewter_city`, `boulder_badge`.

## Local models

| Model | Help | How far (turn) | Turns | s/turn | Source |
| --- | --- | --- | --- | --- | --- |
| Qwen3.8 Flash Next (UD-Q4_K_XL) | `baseline` | starter 161, rival 181 | 200 | 16.5 | First real run, AGENTS.md |
| Qwen3.8 Flash Next | changing, assisted | Pokédex 608 (from the S4 save) | 2,156 | 23 | results_2026-11-30.md |
| Gemma 4 12B (QAT Q4_0) | ladder | starter 42, rival 57, Viridian 184, parcel 310 | 500 | about 12 | results_2026-11-30.md |
| Gemma 4 12B | long-game, from another model's Boulder Badge save | Mt. Moon, no new milestone | 3,083, later to turn 4,037 | | WP7.36, WP7.47 |
| Gemma 4 E4B (Q4_0) | ladder | left the house (10, 12) | 200 each, 2 games | 5 (11 thinking) | AGENTS.md, Nov 30 |
| Gemma 4 26B-A4B (UD-Q4_K_M) | ladder | left the house (4) | 200 | 21 | results_2026-11-30.md |
| Gemma 4 31B (Q4_K_M) | ladder, text only | left the house (4) | 20 | 53 | results_2026-11-30.md |
| Qwen3.6 35B-A3B (Q4_K_M) | ladder | starter 28, rival 39, Viridian 466 | 500 | 17 to 18 | results_2026-11-30.md |
| Ornith 1.5 9B (Q4_K_M) | ladder, text only | starter 92, rival 107, Viridian 155 | 500 | 7 to 9 | results_2026-11-30.md |
| Qwen3.5 9B (heretic v2, Q4_K_M) | ladder, text only | starter 18, rival 91 (lost) | 200 | 6 to 9 | results_2026-11-30.md |
| Inkling-2-Mini (UD-IQ2_XXS) | ladder, text only | starter 181; 28 turns skipped | 200 | 35 to 40 | results_2026-11-30.md |
| Nemotron 3.5 Bolt 74B-A9B | ladder, text only | left the house (3) | 60 | about 31 | results_2026-12-01.md |
| Qwen 4 35B-A3B (UD-Q4_K_M, vision) | long-game, tips, coached from about turn 10,600 | from turn 1,554: Cerulean 5,360, Cascade Badge 5,601, 3 badges by 11,297, Rainbow 13,631, Soul 14,477; still playing at 16,198 | about 14,600 | 11 to 18 | WP7.49, night notes Dec 10 to 12 |

Notes:

- **Gemma 4 12B** had the most trials (about 200 bench trials). Its first game got no starter in 200 turns: it walked through the lab door about 65 times following a finished goal (AGENTS.md, Nov 29). On the stall test E7 it passed 0 of 6 with base help (goals_2026-12-02_night.md).
- **Qwen 4 35B-A3B** passed 19 of 21 bench trials on its first day (Dec 4, AGENTS.md). Its long game believed Mt. Moon blocked for about 3,600 turns; with a scoped route tip it crossed in 31 (WP7.49 to WP7.56). It is the only local model past the third gym.
- **Inkling** thinks although asked not to; 26 of its 28 skipped turns were truncated at the 500-token budget (AGENTS.md, Nov 30).

## Hosted models (OpenRouter)

| Model | Help | How far (turn) | Turns | Cost / speed | Source |
| --- | --- | --- | --- | --- | --- |
| Claude Haiku 5.5 | ladder | starter 25, Viridian 52, parcel 107, Pokédex 121, Pewter 379, Boulder Badge 454 | 500 | $0.0006 and about 2 s a turn | plan_2026-11-30_unattended.md |
| Claude Haiku 5.5 | `baseline` | left 38, starter 98, rival 105 | 200 | | same |
| Claude Haiku 5.5 | `pixels_only` | nothing (never left the bedroom floor) | 200 | | same |
| GPT-6 Luna | ladder | starter 30, Viridian 73, parcel 110, Pokédex 121, then nothing | 500 | $0.0004 a turn | same |
| Qwen3.6 35B-A3B | ladder | starter at 27, 176 or 42 by seed; Pokédex about 220 turns from a save with the parcel | 200 a seed | | same |
| Gemma 4 26B-A4B | ladder | left the house only | 200 | | same |
| Qwen3.8 Flash | long-game, from a Boulder Badge save | Route 4, stopped before Mt. Moon | 1,099 | $0.87 in all | WP7.42 |
| Qwen 4 35B-A3B (one provider) | bench and probes | see what-helped.md | | about $0.0003 a turn | AGENTS.md, Dec 5 |

The Haiku rows (one game each) are the clearest sign that help matters to a capable model too. A knowledge probe (`tools/probe_knowledge.py`, twelve questions on the first hour with no game state) scored Luna 11, Haiku 10, Gemma 4 31B 7, Gemma 4 12B 6, Qwen3.6 35B 5, Gemma 4 26B 5; only Haiku and Luna knew the parcel errand, and Haiku wrote "head north to Viridian City via Route 1" at turn 25, before the game named it. Hosted models' early lead mixes game knowledge with skill (plan_2026-11-30_unattended.md).

## Subscription models (Codex CLI)

All four used the long game's help without tips, pinned goals or the larger memory cap (WP3.11). The CLI adds about 5,000 prompt tokens a call; the first run took about 3.7 s a turn. On one night about one gpt-6.2-astra call in five hung for about 275 s, on the service side (handoff_2026-12-08.md).

| Model | Bench (turns to pass) | From the bedroom | Furthest | Source |
| --- | --- | --- | --- | --- |
| gpt-6.2-astra | E7 11, M2 45, V1 2/2, C1 2/2 | Boulder Badge by 381 | League at 3,386, credits at about 3,589: the first model to finish FireRed here. Stopped by plan at 4,500 | night notes Dec 7-8; handoff_2026-12-08.md |
| gpt-6.2-sol | E7 14, M2 60, V1 2/2, C1 2/2 | starter 15, Viridian 46, Pokédex 70, Boulder Badge 206 (fastest) | 8 badges by 4,674; beat the Elite Four, lost to the Champion at 6,462; the Fly map, unread on that code, then cost about 900 of 3,270 audited turns; beat the Champion and entered the Hall of Fame at 7,451 | same; stop-watcher log, Dec 9 |
| gpt-6.1-terra (game 1) | E7 17, M2 51, V1 2/2, C1 2/2 | Boulder Badge within 400 | Victory Road 3F at 9,140; resumed several times, entered the Hall of Fame at about 16,571 | same; stop-watcher log, Dec 9 |
| gpt-6.1-terra (game 2, no coach) | | rival 23, Pokédex 95, Boulder Badge 248 | 8 badges at 6,110; Elite Four from 8,404; lost to the Champion again and again; still in the Champion's room at about 14,250 | night notes Dec 10 to 12 |
| gpt-6-luna | E7 38, C1 2/2; M2 and V1 failed | Pokédex 114, then about 192 turns in Viridian Forest by 400 | Coached from Dec 9; 8 badges by 21,638; in Victory Road from about 21,800 to past 37,600 | night notes Dec 7-12 |

Three of the four had the Boulder Badge within 400 turns of the bedroom, and three games (gpt-6.2-astra, gpt-6.2-sol, gpt-6.1-terra's first) finished the game. The Codex games found most harness faults after Dec 7: the unread Fly map, warp pads, spinning floors, surfing and cycling moving two tiles a press, double battles (WP2.26 to WP2.29, WP7.60 to WP7.73).

## Seed noise

- Hosted Qwen3.6 35B, same help: starter at turn 27, 176 or 42 by seed; with three extra switches 33, 149 or 20. "The spread between seeds is far larger than any difference between the arms" (plan_2026-11-30_unattended.md).
- Strata does not sample deterministically, so there the same seed does not pair two arms (AGENTS.md, Dec 4).
- Tests chosen on early seeds bias those seeds; the `menu_choice` result counts only the seven later seeds (summary_2026-12-01.md).
