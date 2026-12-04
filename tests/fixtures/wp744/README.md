# Fixtures for WP7.44 (trainers named as the game names them in battle)

- `route3_turn644.state`: hosted Qwen3.8 Flash's game, `runs/20261203-160900_qwen-qwen3.8-flash_resume_full`,
  resumed from `checkpoints/turn_000600.state` with `Gen3Adapter(..., map_style="rays", menu_choice=True,
  choice_types=False)`, its logged actions of turns 601 to 643 replayed (`auto_advance_text`,
  `WalkAround(2.0, 4)`), and `save_checkpoint` called after the observe of turn 644, before its act. Route 3 at
  (15,8); the youngster (17,4), the bug catcher (12,6) and the girl (19,9) are trainers not battled yet. Turn
  644's walk_to (12,6) brings Bug Catcher Colton over; turns 645 to 649 (FIGHT, TACKLE) win the battle.

The Pewter Gym save the tests also use is `tests/fixtures/wp742/pewter_gym_turn454.state`, the same file as
`runs/20261203-195752_anthropic-claude-haiku-5.5_resume_full/trial_1/start/checkpoint.state` (that run resumed
it with fresh memory, as the test does).

Used by `tests/test_wp744.py`.
