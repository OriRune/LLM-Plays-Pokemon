# States for tests/test_results.py (WP2.14)

Each state was saved settled, at the point named, and looked at in the emulator. Four come from
checkpoints of the Nov 29, 2026 run (`runs/20261129-013156_*/trial_1/checkpoints/`, Qwen on Strata),
which are not in the repository, so they cannot be rebuilt by a script here; the steps are given.

| State | From | Steps | What it shows |
| --- | --- | --- | --- |
| `forest_no_pp_battle.state` | checkpoint `turn_001800` | DOWN/UP in the grass until a battle | Viridian Forest, wild Weedle Lv 4, the action menu; Charmeleon Lv 18 with Scratch 0/35 and Ember 0/25 |
| `forest_full_hp_field.state` | checkpoint `turn_001800` | operator command `heal` | Viridian Forest at (12,41), free; Charmeleon Lv 18 at full HP and PP |
| `forest_full_hp_battle.state` | `forest_full_hp_field.state` | DOWN/UP in the grass until a battle | wild Caterpie Lv 4, the action menu, Charmeleon at full HP |
| `viridian_before_old_man.state` | checkpoint `turn_000700` | none | Viridian City (23,17), before the old man's coffee scene; `walk_to (36,10)` walks into it |
| `forest_before_evolution.state` | checkpoint `turn_001500` | the grass and wild battles until Charmander Lv 15 is one hit from Lv 16 | the move list, cursor on SCRATCH; RIGHT, DOWN, A uses Metal Claw, wins, and Charmander evolves |
| `mart_quantity.state` | `tests/fixtures/reader/viridian_mart_shopping.state` | A, A, DOWN A | the Mart's quantity box for POTION, money 2380 (at most 7) |

`moments.json` holds the mode reader's reads at seven of these screens, for the replay test that
runs without the ROM. Regenerate with `UPDATE_RESULTS_FIXTURES=1`.
