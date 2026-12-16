# Small model errors and the harness fixes tried for them

The user's rule (Dec 15, 2026): small, specific mistakes a model makes, where the harness already tells it the truth, are noted here with a quick test of a possible harness fix. A fix is deployed only when the user decides so, case by case; otherwise the error stays one the model works around. A wording that works may also be kept as a measured tip in `tips/`.

Each entry: the model and game, what it got wrong, the harness texts it was shown, what was tried and measured, and the status.

## Surf at 0 battle PP (Dec 15, 2026)

- **Model and game:** Qwen 4 35B-A3B (Strata, UD-Q4_K_M), `runs/20261215-182021_Qwen4-35B-A3B-UD-Q4_K_M_resume_full`, Route 23, T19586 to T19666.
- **The error:** with Blastoise's Surf at 0/15 PP the model said NO to "Would you like to SURF?" or turned back at the shore, believing Surf needs PP outside battle (it does not). It surfed at 0 PP once (T19625) and refused again 30 turns later; the coach's hint at T19680 ended it.
- **What the harness showed:** "To go on over the water, face it and press A to Surf." and the game's own question. True.
- **Test:** replay of the 7 logged moments that offered Surf, 5 samples each, thinking off (`scratchpad surf_probe/probe.py`; the game paused meanwhile).

  | Arm | Wording added to the Surf message and question | Surf tried | Reasoning still says 0 PP blocks it |
  |---|---|---|---|
  | A | none (as logged) | 4 of 35 | 21 |
  | B | "(using a move outside a battle takes no PP)" | 17 of 35 | 12 |
  | C | "(BLASTOISE can use SURF here)" | 10 of 35 | 21 |

  B works where the question or the shore is in front of it (question 3 → 9 of 10, shore 1 → 8 of 10) and not once it has decided to turn back (0 of 15 in both arms). C, a state-only wording, does not change the belief.
- **Status:** not deployed (the user's decision). Kept as the tip `tips/field_moves_no_pp.toml`.

## Strength: the player stays where they are after a push (Dec 15, 2026)

- **Model and game:** the same game, Victory Road 1F, coach notes at T19857, T19978, T20100.
- **The error:** the model planned pushes as if it stepped into the tile the boulder left.
- **What the harness showed:** the facts line said only "a press toward a boulder pushes it one tile, when the tile past it is free"; the result line already said "and you stayed at (9,19)".
- **Test:** none; a consistency fix of the harness's own texts.
- **Status:** deployed with the user's approval (599d8de): the facts line and the map's boulder notes add "you stay where you are". The game was restarted on it at T20159 (`runs/20261215-222209_*`); its effect is to be read from the next audit.
- **Correction (Dec 16):** the first wording ended "so the next press toward it pushes it again", which is false: after a push the player stays, so the next press steps into the tile the boulder left and the one after pushes again (the game's own results at T20271 and T20411; flagged by the coach four times). Corrected to "...the next press that way steps into the tile it left, and the one after pushes it again". On the wrong wording the model still opened the gate at T20412 (1F (12,14..15) open). Lesson: check a mechanic in the logged results before writing it into a facts line.
