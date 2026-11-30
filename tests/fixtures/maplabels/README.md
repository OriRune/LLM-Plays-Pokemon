# Fixtures for WP7.13 (labels on the text map, the exploration target, a goal's place)

Copied unchanged from the checkpoints of the Gemma 4 12B run of Nov 29, 2026
(`runs/20261129-164421_gemma-4-12b-it-qat-q4_0_open_run_full/trial_1/checkpoints/`), in which the
model walked in and out of its own front door looking for "Professor Oak's house".

- `pallet_turn50.state` and `pallet_turn50.state.adapter.json`: `turn_000050.state` and its adapter
  sidecar. Pallet Town at (6,8), just below the door of the player's house, no party. The memory
  holds the town, both floors of the player's house and the rival's house; the door (6,7) has been
  used 15 times, the signs (4,7) "RED's house" and (9,11) were read, (13,7) and (5,14) were seen and
  not read. The sidecar is from before WP7.13: its labels say "Player's House", which loading turns
  into "your house".
- `house_turn70.state` and `house_turn70.state.adapter.json`: `latest.state` of the same run at turn
  70 and its sidecar. The player's house 1F, on the exit mat (4,8), Mom at (8,4) talked to.

Used by `tests/test_map_memory.py` and `tools/probe_map.py` (the house).
