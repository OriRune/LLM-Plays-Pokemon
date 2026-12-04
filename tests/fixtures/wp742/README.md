# Fixtures for WP7.42 (nine items from the audit of hosted Qwen3.8 Flash's long game)

Saves of `runs/20261203-160900_qwen-qwen3.8-flash_resume_full` (turns 455 to 1553, resumed from Haiku's
badge save). Unless said otherwise each was made by resuming a numbered checkpoint of the run with
`Gen3Adapter(..., map_style="rays", menu_choice=True)`, replaying the logged actions turn by turn
(`auto_advance_text`, `WalkAround(2.0, 4)`; every turn's feedback matched the log but for the new
WP7.42 sentences and the trailing space some logged lines carry) and calling `save_checkpoint` after
the observe of the named turn, before its act. Each is a state and its adapter sidecar.

- `pewter_gym_turn454.state`: the run's own start save (`trial_1/start/checkpoint.state`), copied.
  Pewter City Gym; the memory, an earlier game's, holds Pewter City's reach with the tile below the
  door (25,4) (item 2). `turns_455_468.jsonl` holds the logged actions, feedback and target line of
  turns 455 to 468, replayed by the test.
- `pewter_turn626.state`: from `turn_000600`. Pewter City at (20,34); T626 sent walk_to (20,31), A, and a
  step up opened the sign at (20,30) (item 9).
- `movelist_turn769.state`: from `turn_000750`. Mt. Moon B1F, a wild Paras battle with the move list
  open, the cursor on BUBBLE at 0 PP (item 5).
- `route4_turn900.state`: the checkpoint `turn_000900`, copied. Route 4 west of its rocks at (17,14)
  (item 1).
- `moon1f_turn916.state`: from `turn_000900`. Mt. Moon 1F at (19,32); T916's walk_to (26,32) was cut by a
  wild Zubat after 5 of 46 steps (item 4).
- `route4_turn1087.state`: from `turn_001050`. Route 4 at (11,6) below the Pokémon Center's two-tile sign
  (10..11,5); T1087 walked into (11,5) (item 8). Its memory also backs item 3 (Pewter City - Museum 1F
  holds a person at (21,9)).
- `route3_turn1201.state`: from `turn_001200`. Route 3 at (74,0), just after crossing from Route 4; T1201
  crossed back, the 4th crossing in 4 acts (item 6).

Used by `tests/test_wp742.py`.
