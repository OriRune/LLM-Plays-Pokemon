# Fixtures for WP2.20 (the TM Case and teaching a TM)

- `late_turn3537.state` and its adapter sidecar: a copy of `manual_003537.state` from
  `runs/20261203-053515_gemma-4-12b-it-qat-q4_0_resume_full/trial_1/checkpoints/` (the Gemma 4 12B game,
  saved by the operator at turn 3537): Wartortle Lv 32 and Magikarp, the TM Case with TM09 Bullet Seed,
  TM39 Rock Tomb and TM46 Thief. Neither Pokémon can learn any of the three (`sTMHMLearnsets`), which
  the party menu in TM mode now shows as NOT ABLE!.

The other saves `tests/test_tm_case.py` uses are `tests/fixtures/wp219/field_turn2839.state` (the same game
in Mt. Moon, Wartortle with four moves), `tests/fixtures/wp219/battle_turn2845.state`, the S5 state and
`tests/fixtures/results/mart_quantity.state`; the TMs a test teaches or sells are given with the operator's
`give` command, so no further saves are kept.
