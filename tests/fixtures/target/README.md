# Fixtures for WP7.17 (the exploration target, second version)

Copied unchanged from the checkpoints of the Gemma 4 12B run of Nov 29, 2026
(`runs/20261129-192715_gemma-4-12b-it-qat-q4_0_open_run_full/trial_1/checkpoints/`), which ran with
`explore_target` on and followed the first version's line on 9 of 159 turns.

- `pallet_turn150.state` and `pallet_turn150.state.adapter.json`: `turn_000150.state` and its adapter
  sidecar. Pallet Town at (16,14), outside Oak's lab, before the starter. The memory has stood at
  (3,3) and (3,4) while the old line named (5,3) for 74 turns, and has never seen the north edge
  (12..13, 0) with the tile past it. The sidecar is from before WP7.17 (no `targets`, no `rim`): it
  shows that older sidecars load.

Used by `tests/test_target.py`.

## WP7.18

Copied unchanged from the checkpoints of the Gemma 4 12B run of Nov 29, 2026, 22:13
(`runs/20261129-221331_gemma-4-12b-it-qat-q4_0_open_run_full/trial_1/checkpoints/`), whose target
line skipped Pallet Town's north edge on turns 59 to 89 and named the south of Route 1, behind the
player, on turns 158 to 180. Both sidecars are from before WP7.18 (targets held in four items).

- `lab_rival_done.state` and `.adapter.json`: `milestone_rival_battle_done.state`, turn 57, in Oak's
  lab right after the rival battle. The memory holds the stop at Pallet Town (13,1) from act 37
  (Oak's "Hey! Wait!", which carried the player into the lab), the stop at the lab's (7,8) from act
  45 (the rival's "Wait, RED!") and the town's north edge held as the target since act 32.
- `route1_turn150.state` and `.adapter.json`: `turn_000150.state`, Route 1 at (17,27), the north side
  held as the target since act 127.

## WP7.22

Copied unchanged from the checkpoints of the Gemma 4 26B-A4B run of Nov 30, 2026, 04:56
(`runs/20261130-045610_gemma-4-26B-A4B-it-UD-Q4_K_M_open_run_full/trial_1/checkpoints/`), which never
left Pallet Town: its north side timed out as the target at turn 173 and ground not walked was named
after it, Oak's lab named Rival's House from turn 121, and UP x4 from (16,17) walked into the lab sign
at (16,16) on turns 168 to 179.

- `gemma26_turn100.state` and `.adapter.json`: `turn_000100.state`, in Pallet Town at (16,14) before the
  starter; the town's north side held as the target, the lab's class-4 target is Pallet Town.
- `gemma26_turn150.state` and `.adapter.json`: `turn_000150.state`, in Oak's lab at (10,12); the
  town's north side held at (11,4), the lab sign at (16,16) read 3 times.

Used by `tests/test_target_keep.py`.

## WP7.23

Copied unchanged from the checkpoints of the Qwen 3.6 35B-A3B run of Nov 30, 2026, 07:03
(`runs/20261130-070337_Qwen3.6-35B-A3B-Q4_K_M_open_run_full/trial_1/checkpoints/`), whose target line
named the north of Route 1 from (12,25) on turns 72 to 121 (on the last with the player north of it)
and the west side after the model jumped the ledges south (turns 142 to 150).

- `qwen36_turn50.state` and `.adapter.json`: `turn_000050.state`, Pallet Town at (3,7) before the
  north edge was crossed, with the starter.
- `qwen36_turn100.state` and `.adapter.json`: `turn_000100.state`, Route 1 at (8,32), in a wild battle
  with the Pokémon list open (the run's turns 101 to 107 win it).
- `qwen36_turns_101_150.json`: the run's logged actions, feedback and target line of turns 101 to 150
  (from `trial_1/turns.jsonl`), replayed by the test.

Used by `tests/test_target_side.py`.

## WP7.24

Copied unchanged from the checkpoints of the Qwen 3.6 35B-A3B run of Nov 30, 2026, 09:37
(`runs/20261130-093757_Qwen3.6-35B-A3B-Q4_K_M_resume_full/trial_1/checkpoints/`, the third run of the
chain), whose line named the east of the Viridian Pokémon Center on turns 476 to 478, ground in Rival's
House or upstairs from the lab and the house on 23 turns, and the east of Route 1 on turns 340 to 379.
Both sidecars are from before WP7.24 (no `closed`).

- `qwen36_turn350.state` and `.adapter.json`: `turn_000350.state`, Route 1 at (12,39); the east side of
  Route 1 held since act 284, Rival's House held as the lab's class-4 target since act 298.
- `qwen36_turn466.state` and `.adapter.json`: `milestone_reached_viridian_city.state`, turn 466, at the
  south edge of Viridian City.
- `qwen36_turns_351_387_467_478.json`: the run's logged actions, feedback and target line of turns 351
  to 387 and 467 to 478 (from `trial_1/turns.jsonl`), replayed by the test.

Used by `tests/test_target_rooms.py`.

## WP7.25

Copied unchanged from the checkpoints of the Qwen 3.5 9B run of Nov 30, 2026, 13:24
(`runs/20261130-132436_qwen35-9b-heretic-v2-eq-v5.1-Q4_K_M_open_run_text_only/trial_1/checkpoints/`),
whose line named Pallet Town's north edge on turns 147 to 168 and, after it timed out, the Rival's House
door (15,7) on turns 169 to 200.

- `qwen35_9b_turn150.state` and `.adapter.json`: `turn_000150.state`, Pallet Town; the north edge held
  as the target, given in 7 acts of 25.
- `qwen35_9b_turns_151_200.json`: the run's logged actions, feedback and target line of turns 151 to 200
  (from `trial_1/turns.jsonl`), replayed by the test.

Used by `tests/test_target_edges.py`.

## WP7.31

Copied unchanged from the checkpoints of the Gemma 4 12B game of Dec 1, 2026, 11:22
(`runs/20261201-112234_gemma-4-12b-it-qat-q4_0_open_run_full/trial_1/checkpoints/`, `menu_choice` on),
whose line called Pallet Town's north "not seen" on 105 town prompts after the player had crossed it
(turn 106) and stood on it again (turn 126), with only the two top corners left, and named "In Pallet
Town (...): the north side has not been seen" on 35 more from the houses and the lab.

- `gemma12_names_turn100.state` and `.adapter.json`: `turn_000100.state`, Pallet Town before the north
  edge was crossed; the edge held as the target.
- `gemma12_names_turn150.state` and `.adapter.json`: `turn_000150.state`, Pallet Town at (16,14); the
  north side held as the target at (15,2) since act 125, 17 of the 24 columns seen past the north edge.
- `gemma12_names_turns_101_150.json`: the run's logged location, actions, feedback and target line of
  turns 101 to 150 (from `trial_1/turns.jsonl`), replayed by the test.

Used by `tests/test_target_corners.py`.

## WP7.36

Copied unchanged from the checkpoints of the Gemma 4 12B run of Dec 2, 2026, 18:09
(`runs/20261202-180958_gemma-4-12b-it-qat-q4_0_resume_full/trial_1/checkpoints/`, turns 455 to 854, the
local 12B's first game past the Boulder Badge), whose line named the trees of Route 3's north-west
corner ("(11,5)", up to 74 steps west) on 82 prompts of turns 553 to 715, and sides of a closed pocket
of Mt. Moon B2F on every shown prompt of turns 801 to 854.

- `gemma12_later_turn700.state` and `.adapter.json`: `turn_000700.state`, Route 3 at (55,5); the north
  side held at (11,5).
- `gemma12_later_turn800.state` and `.adapter.json`: `turn_000800.state`, Mt. Moon B2F at (29,26), in
  the pocket below the ladder at (17,31).
- `gemma12_later_turns_701_722.json`, `gemma12_later_turns_801_854.json`: the run's logged location,
  actions, feedback and target line of those turns (from `trial_1/turns.jsonl`), replayed by the test.

Used by `tests/test_target_reach.py`.

## WP7.37

Copied unchanged from the Gemma 4 12B run of Dec 2, 2026, 20:10
(`runs/20261202-201027_gemma-4-12b-it-qat-q4_0_resume_full/trial_1/checkpoints/`), whose line named
an unused door of Pewter City, 4 exits away, on 139 prompts of turns 1200 to 1710 in Mt. Moon B1F,
each time 1F's unused stairs (19,14), 1 exit away, had timed out.

- `gemma12_moon_turn1705.state` and `.adapter.json`: `manual_001705.state`, Mt. Moon B1F at (37,36);
  Pewter City held as the class-4 target since act 1695, 1F set aside at that act.
- `gemma12_moon_turns_1706_1723.json`: the logged location, actions, feedback and target line of turns
  1706 to 1723 of the run resumed from that save (`runs/20261203-004056_*/trial_1/turns.jsonl`, the code
  before WP7.37), replayed by the test.

Used by `tests/test_target_rank.py`.

## WP7.38

Copied unchanged from the checkpoints of the Gemma 4 12B run of Dec 3, 2026, 00:54
(`runs/20261203-005427_gemma-4-12b-it-qat-q4_0_resume_full/trial_1/checkpoints/`), whose line named an
unused door of Pewter City, 4 and 5 exits away, from Mt. Moon B1F and B2F on 332 prompts of turns 1751
to 2400, while 1F, 1 and 2 exits away, had sides not seen.

- `gemma12_moon_turn2300.state` and `.adapter.json`: `turn_002300.state`, Mt. Moon B2F at (32,29), in the
  pocket below the ladder (17,31).
- `gemma12_moon_turn2350.state` and `.adapter.json`: `turn_002350.state`, Mt. Moon B1F at (41,30); Pewter
  City held as the class-4 target since act 2318.
- `gemma12_moon_turns_2301_2350.json`: the logged location, actions, feedback and target line of turns
  2301 to 2350 (from `trial_1/turns.jsonl`), replayed by the test.
- `gemma12_moon_walk_fossils.state` and `.adapter.json`: not a checkpoint of the run but a save made on a
  walk that followed only the target line from `gemma12_moon_turn2350.state` (139 acts, running from
  wild battles): Mt. Moon B2F at (12,25), reached through 1F's stairs (5,6), B1F's west part and its
  stairs (22,18); the fossils at (13,7) and (14,7) that close the way to B2F's stairs (5,10) are off
  the screen.

Used by `tests/test_target_kinds.py`.
