# Fixtures for WP8.19

Copied unchanged from the checkpoints of the 1,006-turn Gemma 4 12B game of Dec 2, 2026
(`runs/20261202-130225_gemma-4-12b-it-qat-q4_0_resume_full/trial_1/checkpoints/`), which carried Oak's
Parcel in Viridian City and never went south to Pallet Town. Each file keeps its adapter, knowledge and
loop sidecars. Used by `tests/test_wp819.py`.

- `gemma12_long_turn_000350.state`: Viridian City - House, turn 350. "Deliver Oak's Parcel to Professor
  Oak" waits (the ladder parked it on turn 348 on the old man's stop); the model sent it again on turns
  355 and 356 and was refused both times.
- `gemma12_long_turn_000650.state`: Route 22, turn 650. The lab door has 37 passes, which the ladder
  offered as what blocked "Find Professor Oak's Lab in Pallet Town" on turn 671.
- `gemma12_long_turn_000850.state`: Viridian City at (36,20), turn 850, 13 places in memory, the old man's
  stop at (22,11) firm. The "Other places" line, `go_to "OAK POKÉMON RESEARCH LAB"` (turn 864), the stop as
  evidence, and the goal note for "Talk to the fat man at (13,17)" written in Oak's lab (turn 339).
