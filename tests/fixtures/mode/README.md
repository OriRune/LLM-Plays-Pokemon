# Mode reader fixtures (WP2.4, WP2.4b)

Both JSON files are written by `test_capture` in `tests/test_mode.py`:

    UPDATE_MODE_FIXTURES=1 .venv/bin/python -m pytest tests/test_mode.py -k capture

Every moment is reached from a save state by the scripted scenarios in
`tests/test_mode.py` (the same press-then-wait-for-idle driver the tests use), so the
emulator reproduces it exactly; review the diff after regenerating.

- `moments.json`: for each of the 19 states in `states/firered/`, and for the first frame of
  every distinct (mode, detail, idle, lag) combination met in each scenario
  (`<scenario>:<detail>:<idle|busy>[:lag]`), every memory range `read_mode` read at that
  frame (address and bytes, hex) and the answer it gave. The replay tests run `read_mode`
  on these recordings without the ROM. Some ROM bytes are included where the reader follows
  a pointer into it (map script tables, the current battle script command, menu labels and
  message templates).
- `sequences.json`: for each scenario, the sequence of (mode, detail, idle) segments over
  every frame, and the (detail, waiting_for, text) the driver saw each time it pressed a
  button.

## Save states made for WP2.4b

Built by `build_mode_states.py` (about 10 s; `.venv/bin/python
tests/fixtures/mode/build_mode_states.py`), each played through `Gen3Adapter.act` from
`states/firered/s5_viridian_pokedex.state`. The script's docstring says what each holds;
two are patched in RAM first (party HP, and Charmander's level, experience and moves), the
way `tests/fixtures/party/codec.py` patches states, after which the game itself draws and
runs every screen.

| State | Shows | Used by |
| --- | --- | --- |
| `mode_wild_pidgey.state` | Route 1, wild Pidgey at the action menu, 5 Poké Balls | `catch_and_name` |
| `mode_two_mons.state` | Route 1 grass, Charmander and the Pidgey caught | `build_mode_states.py` |
| `mode_low_hp_battle.state` | wild battle, both Pokémon at 1 HP | `faint_and_whiteout` |
| `mode_learn_move_battle.state` | wild battle, Charmander Lv 12 one point short of Lv 13, four moves | `learn_move` |

A rebuild gives the same states as long as `s5_viridian_pokedex.state` and the adapter's
settling are unchanged; a change in what the reader reports idle changes press timing and
so the game's random numbers, so rebuild and re-capture together.
