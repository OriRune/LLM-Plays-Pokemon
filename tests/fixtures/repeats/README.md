# Fixtures for WP7.12 (doors used again and again, untried lists that point somewhere)

Copied unchanged from the checkpoints of the 200-turn Gemma 4 12B run of Nov 29, 2026
(`runs/20261129-145220_gemma-4-12b-it-qat-q4_0_open_run_full/trial_1/checkpoints/`), which went in
and out of Oak's lab about 30 times and pressed A at one Poké Ball eight turns running.

- `lab_turn100.state` and `lab_turn100.state.adapter.json`: `turn_000100.state` and its adapter
  sidecar. Oak's lab before the starter (Oak has not come yet), the player at (4,2) facing up at a
  small red device, no party. The sidecar is from before WP7.12 (exits with eight items, people with
  seven, no `sign_tiles`, no `acts`): it shows that old sidecars load with every count at 0.
- `turn150_memory.adapter.json`: the adapter sidecar of `turn_000150.state` (the state itself is
  not needed): the exploration memory of turn 150, when everything in the lab had been checked and
  the area notice fired there with nothing to say.

Used by `tests/test_repeats.py`.
