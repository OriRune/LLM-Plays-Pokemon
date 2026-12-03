# Fixtures for WP2.19 (item descriptions, and the paralysis of T2845)

Saves of the Gemma 4 12B game of Dec 3, 2026 (`runs/20261203-053515_gemma-4-12b-it-qat-q4_0_resume_full`).
Each was made by resuming `turn_002800` with `Gen3Adapter(..., map_style="rays", menu_choice=True)`,
replaying the logged actions turn by turn (`auto_advance_text`, `WalkAround(2.0, 4)`; every turn's feedback
matched the log but for WP7.39's new wording at T2840 and T2843) and calling `save_checkpoint` after the
observe of the named turn, before its act. Each is a state and its adapter sidecar.

- `field_turn2839.state`: Mt. Moon B1F, free, Wartortle Lv 30 and Magikarp; the bag holds Antidote,
  Escape Rope, Star Piece; Teachy TV, TM Case; Poké Ball x5. T2839 walked to the ladder at (26,36).
- `battle_turn2845.state`: Mt. Moon B2F, a wild Paras battle at the action menu, the same bag. T2845 chose
  FIGHT, Water Gun; the Paras used Stun Spore and the result line did not say Wartortle was paralysed.

Used by `tests/test_wp219.py`.
