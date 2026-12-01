# Fixtures for WP7.25 (the naming screen's results)

Copied unchanged from the checkpoints of the Qwen 3.5 9B run of Nov 30, 2026, 13:24
(`runs/20261130-132436_qwen35-9b-heretic-v2-eq-v5.1-Q4_K_M_open_run_text_only/trial_1/checkpoints/`),
which typed "AAAAAAAAAM" on Bulbasaur's nickname screen over turns 22 to 32 while every press read
"Pressed A: the screen changed."

- `qwen35_9b_turn18.state` and `.adapter.json`: `milestone_starter_obtained.state`, turn 18, in Oak's
  lab with "Do you want to give a nickname to this BULBASAUR?" waiting.
- `qwen35_9b_turns_19_33.json`: the run's logged actions, feedback and target line of turns 19 to 33
  (from `trial_1/turns.jsonl`), replayed by the test.

Used by `tests/test_naming.py`, which also reaches the naming screen from `states/firered/fx_yes_no.state`.
