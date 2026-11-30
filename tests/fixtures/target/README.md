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
