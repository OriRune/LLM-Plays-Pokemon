# WP8.20 fixtures

From the Gemma 4 12B game of Dec 2 to 3, 2026 (`runs/20261203-053515_gemma-4-12b-it-qat-q4_0_resume_full`, config `configs/long_12b_later.toml`, map style `rays`).

- `gemma12_moon_turn_002650.state` and `.adapter.json`: that run's `turn_002650` checkpoint, copied unchanged. Mt. Moon B2F at (28,26), in the pocket whose item ball (24,6) and stairs (25,21) the explored text marks "no way found from here". The goal note of turn 2650 is reproduced from it.
- `zubat_confused.state`: the run's `turn_003400` checkpoint with the logged replies of turns 3401 to 3445 played through `Gen3Adapter.act` (rays map, `menu_choice`, `walk_around`, auto-advance), every turn's position and mode matching the log; saved at the start of turn 3446, in the battle with a wild Zubat Lv 11, Wartortle confused (`status2` 0x3, 2 turns later 0x2) after "WARTORTLE became confused!" (T3445). No sidecar: load it with `bridge.load_state`.
