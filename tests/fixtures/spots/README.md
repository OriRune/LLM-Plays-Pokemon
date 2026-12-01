# Fixtures for WP7.26 (what is at a goal's coordinates now)

Copied unchanged (the state and its adapter sidecar) from checkpoints of three runs of Nov 30, 2026:

- `qwen35_turn50`, `qwen35_turn100`, `qwen35_turn200`: `turn_000050/100/200.state` of
  `runs/20261130-132436_qwen35-9b-heretic-v2-eq-v5.1-Q4_K_M_open_run_text_only`. Oak's lab at (12,2)
  with the rival at (10,5); the lab at (11,5) after the rival battle, the rival gone; Pallet Town at
  (13,6). The model held "Talk to the spiky-haired boy at (10,5)" from turn 48 to 172, the last 50
  turns in Pallet Town.
- `ornith_turn100`: `turn_000100.state` of `runs/20261130-105846_Ornith-1.5-9B-Q4_K_M_open_run_text_only`,
  the rival battle in the lab (no tile map: no sentence).
- `ornith_turn400`: `turn_000400.state` of `runs/20261130-114501_Ornith-1.5-9B-Q4_K_M_resume_text_only`,
  Viridian City at (25,12) below the house door (used 38 times), the old man at (21,11).
- `qwen36_turn200`: `turn_000200.state` of `runs/20261130-070337_Qwen3.6-35B-A3B-Q4_K_M_open_run_full`,
  Oak's lab at (2,10) below the worker.

Added for WP7.28, copied the same way from the first two runs with goal notes and the event log
(Nov 30, 2026):

- `qwen36b_turn150`: `turn_000150.state` of `runs/20261130-191740_qwen-qwen3.6-35b-a3b_open_run_full`,
  Pallet Town at (16,14). The boy of Route 1 at (20,16) was talked to once (turn ~130); the model
  kept "Talk to the boy at (20,16) in Route 1" from turn 113 to 166.
- `gemma26_turn100`: `turn_000100.state` of `runs/20261130-191744_google-gemma-4-26b-a4b-it_open_run_full`,
  Oak's lab at (11,3) before the starter, the three item balls at (8,4), (9,4), (10,4) on screen;
  the bookshelf (10,8) is looked at from (10,9).
- `gemma26_left_house`: `milestone_left_house.state` of the same Gemma run, Pallet Town at (6,8)
  below the house door; UP enters the 1F, whose stairs at (10,2) lead to the 2F's at (10,2).

Used by `tests/test_spots.py`.
