# Party menu fixtures (WP2.15)

Save states for `tests/test_party_menu.py`, copied unchanged from the checkpoints of the real run
`runs/20261129-125250_qwen3.8-flash-next-unsloth-ud-q4_k_xl_resume_full/trial_1/checkpoints/`
(Qwen3.8-Flash-Next on Strata, Nov 29, 2026). Only the `.state` files were copied; the tests
start them with `Gen3Adapter.start` (idle offset 0), not with the checkpoint sidecars, so the
wild encounter and battle rolls follow from that start.

| State | Where | Party | Used for |
| --- | --- | --- | --- |
| `turn_002050.state` | Viridian Forest (39,41), free | Charmeleon 19, Caterpie 4, Weedle 3, Pikachu 5 (4/18) | the field menu's SWITCH: cancel and swap |
| `turn_002100.state` | Viridian Forest, Bug Catcher's battle at the action menu, Caterpie in vs Metapod 71% | Caterpie 5, Charmeleon 19, Weedle 3, Pikachu 5 | a switch that uses the turn, then "Will RED change POKéMON?" YES |
| `turn_002150.state` | Viridian Forest (39,58) in tall grass, free | Caterpie 6, Charmeleon 19, Weedle 3, Pikachu 5 | a wild battle (LEFT, RIGHT, LEFT, RIGHT starts one): switch to Weedle, open the menu again |
