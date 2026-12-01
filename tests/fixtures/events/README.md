# Fixtures for WP7.27 (the event log)

- `viridian_mart_door.state`: Viridian City at (36,20), one tile below the Mart door, facing right,
  before the clerk's parcel scene (`VAR_MAP_SCENE_VIRIDIAN_CITY_MART` 0). Made from the turn-300
  checkpoint of the Gemma 4 12B run resumed on Nov 29, 2026
  (`runs/20261129-231317_gemma-4-12b-it-qat-q4_0_resume_full/trial_1/checkpoints/turn_000300.state`;
  that run took the parcel at turn 310) by `Gen3Adapter.resume(..., keep_memory=False)` and one
  `walk_to [36, 20]`, then `bridge.save_state`. Pressing UP enters the Mart and starts the scene.

Used by `tests/test_events.py`, which also uses `tests/fixtures/reader/lab_with_parcel.state` (Oak's
Pokédex scene) and `states/firered/` (the starter, a wild battle, Pallet Town).
