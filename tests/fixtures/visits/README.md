# Fixtures for WP7.15 (the visit record)

Copied unchanged from the checkpoints of the Gemma 4 12B run of Nov 29, 2026
(`runs/20261129-173123_gemma-4-12b-it-qat-q4_0_open_run_full/trial_1/checkpoints/`), which went
between Oak's lab, the town, the rival's house and the player's house for over 100 turns.

- `lab_turn100.state` and `lab_turn100.state.adapter.json`: `turn_000100.state` and its adapter
  sidecar. Oak's lab before the starter, the player at (4,11) beside a scientist, no party. The
  sidecar is from before WP7.15 (exploration memory with `acts` 100 and the WP7.12 counts, no
  `stays`): it shows that old sidecars load and count visits from then on.

Used by `tests/test_visits.py`.
