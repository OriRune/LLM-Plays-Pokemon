# Readings for tests/test_pc.py (WP2.16)

No states are kept here: the ROM tests in `tests/test_pc.py` drive to every PC screen through
`Gen3Adapter.act` from `states/firered/s1_bedroom.state` (the bedroom PC at (1,1), with a Potion in
item storage) and `states/firered/s5_viridian_pokedex.state` (the Viridian City Pokémon Center's
PC at (11,1)), in about a second each.

`moments.json` holds the mode reader's reads at 15 of those screens (the PC choice, the player's
PC menu, item storage, the withdraw list, its submenu, both quantity boxes, the withdraw and
deposit messages, the deposit bag, the Pokémon storage menu and its refusal, the boxes and the
"Continue BOX operations?" box), for the replay test that runs without the ROM. Regenerate with
`UPDATE_PC_FIXTURES=1`. Set `PC_FRAMES=DIR` to save the frame of every reading the tests check.
