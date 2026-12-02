# Fixtures for WP8.18 (the goal ladder)

Copied unchanged from the checkpoints of the Gemma 4 12B run of Dec 1, 2026
(`runs/20261201-112234_gemma-4-12b-it-qat-q4_0_open_run_full/trial_1/checkpoints/`), which held
"Go to Professor Oak's house" (written turn 69) for over 200 turns and went through the lab door 47
times by turn 250. Each file keeps its adapter, knowledge and loop sidecars.

- `gemma12_turn_000250.state`: Pallet Town, turn 250. The goal ladder's evidence for the Oak goal is
  pinned in `tests/test_ladder_evidence.py`.
- `gemma12_turn_000200.state`: Oak's lab, turn 200. `FLAG_SYS_QL_DEPARTED` is set indoors, so the
  progress tokens' `flags:N` is 121 here and 120 at turn 250; the story mark must be the same.
- `gemma12_milestone_starter_obtained.state`: turn 86, the starter just received; its story mark differs.

The bench's memory saves `states/bench/e2_stale_goal.state` and `e4_starter.state` are used from where
they are.
