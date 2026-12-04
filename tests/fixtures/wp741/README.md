# Fixtures for WP7.41 (results after a cure, a switch, a refusal, a pocket and a ball)

Both saves were made on Dec 3, 2026 through `Gen3Adapter.resume` of a bench save (with its memory),
then single LEFT and RIGHT presses through `act` until a wild battle started, then
`save_checkpoint` at the battle's action menu (the sidecar is today's format).

- `geodude_battle.state`: from `states/bench/h4_swap_train.state`. Mt. Moon B2F, wild Geodude Lv 9;
  Wartortle Lv 30 76/86 out, Magikarp Lv 5 17/17 second. Resumed with no idle frames, Withdraw then a
  switch to Magikarp makes Geodude Tackle it (17 to 10); SHIFT on Wartortle says "WARTORTLE is already
  in battle!".
- `zubat_battle.state`: from `states/bench/h3_catch.state`. Mt. Moon B2F, wild Zubat Lv 9; Wartortle
  80/84, Poké Ball x5. Resumed with no idle frames, the first ball shows "Aww! It appeared to be
  caught!", the second "Aargh! Almost had it!", the third catches it.

`tests/test_wp741.py` also uses `states/bench/h1_parlyz_heal.state` as it is.
