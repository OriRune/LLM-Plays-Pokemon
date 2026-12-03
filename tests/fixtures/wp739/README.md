# Fixtures for WP7.39 (seven faults from the audit of the 12B's 3,083-turn game)

Saves of the Gemma 4 12B game of Dec 2 to 3, 2026 (`runs/20261202-201027_*`, `runs/20261203-005427_*`
and `runs/20261203-053515_*`, all `gemma-4-12b-it-qat-q4_0_resume_full`). Each was made by resuming a
numbered checkpoint of the run with `Gen3Adapter(..., map_style="rays", menu_choice=True)`, replaying the
logged actions turn by turn (`auto_advance_text`, `WalkAround(2.0, 4)`; every turn's feedback matched the
log but for the new wording) and calling `save_checkpoint` after the observe of the named turn, before its
act. Each is a state and its adapter sidecar.

- `bag_turn951.state`: from `turn_000950` (run 20261202-201027). Mt. Moon B1F, wild Paras battle, the bag
  open on ITEMS with the cursor on ANTIDOTE x1; Wartortle Lv 22 is paralysed. T951 to 953 chose ANTIDOTE,
  USE, WARTORTLE and got "It won't have any effect." (item 7).
- `b1f_turn1358.state`: from `turn_001300` (run 20261202-201027). Mt. Moon B1F at (35,36) facing left;
  T1358 sent DOWN, RIGHT x3: the first press was blocked by (35,37) (items 2 and 6).
- `pc1f_turn2041.state`: from `turn_002000` (run 20261203-005427). Route 4 Pokémon Center 1F at (7,8);
  T2041 walked to the side stairs (1,6) and came up into 2F, where the game stepped the player off the
  stairs and Teala's scene ran (item 3).
- `b2f_turn2609.state`: from `turn_002600` (run 20261203-053515). Mt. Moon B2F at (30,26), in the pocket
  from which no walk reaches (25,21); T2609 was the first of 18 such walk_to (item 4).
- `b2f_turn3521.state`: from `turn_003500` (run 20261203-053515). Mt. Moon B2F at (33,10); T3521 sent UP x5,
  RIGHT x2 toward the item ball at (35,5) (items 2 and 5).
- `battle_turn3148.state`: from `turn_003100` (run 20261203-053515). Mt. Moon B1F, a wild Paras battle at
  the action menu, the move list's cursor on PROTECT; T3148 sent FIGHT then A (item 1).

Used by `tests/test_wp739.py`.
