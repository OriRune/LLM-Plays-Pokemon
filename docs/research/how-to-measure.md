# How to measure a change

How the results in these pages were produced, so you can test your own change the same way. The tools are in `tools/`; each documents its usage in its docstring.

## Principles

- **One switch at a time.** Compare a config with one that differs in one setting, and diff the runs' recorded `config.toml` files before reporting: a preset can switch things on silently. Early bundles said nothing about any one switch (summary_2026-12-01.md).
- **Several seeds.** Three seeds an arm shows only big effects; the clearest results here used 6 to 10 seeds or paired designs of 42 to 84 trials.
- **Write the bar down first.** Several "promising" results missed their pre-set bars. If you chose a test on some seeds, count only the others.
- **Read the logs.** Several wins came from something other than the switch (an offer never sent, a goal dropped by itself).
- **Check every claimed fault before fixing it.** Log readers are often wrong: one reader's "phantom gap" was a real fence the map showed correctly (AGENTS.md).

## The bench (`tools/bench.py`)

A test is a save, a pass condition, fail conditions that end the trial at once (such as `whited_out`), and a turn budget (WP5.4). Each trial is an ordinary, replayable run folder.

```
.venv/bin/python tools/bench.py list
.venv/bin/python tools/bench.py run CONFIG_A.toml CONFIG_B.toml --tests B3,B5 --seeds 3
.venv/bin/python tools/bench.py run CONFIG.toml --group battles --seed-list 4,5,6
.venv/bin/python tools/bench.py report runs/bench --md report.md
```

- Bench seed n is trial seed `run.base_seed + n`, and each seed idles a different number of frames first, so seeds meet different games even on a server that samples the same way.
- Finished (test, config digest, seed) triples are skipped, so a stopped bench restarts with the same command. Editing a config changes its digest: use new seed numbers then.
- `--budget N` makes a smoke run that is never counted as the full test; `CONFIG.toml@H1,H3` limits a config to some tests.
- `report` gives `passed/trials (median turns of the passes)` per test and config, then battle outcomes and, for errands, when the start map was first left.

Groups: `battles` (B1 to B8), `errands` (E1 to E7, including the stalled "Oak's house" save E7), `skills` (H1 to H4: cure, heal, catch, train, with variants that pin the goal or clean the memory), `memory` (M1, M2: before Mt. Moon with the model's memory as it was, corrected, or empty), `stalls` (V1, C1), `catch` and `catchn` (Route 25), and the `tie*` and `retreat` groups of the paired experiments.

### The start saves are not shipped

The bench's start saves are built from real games and are not in the public repository. They are rebuilt from their source runs with:

```
.venv/bin/python tools/bench.py build [--tests B4,E1] [--from-runs DIR] [--out DIR]
```

Each test's recipe names its source run, turn, and changes (goals to drop, stops to add, seen texts to carry from the log, sidecars to seed). Without those runs, make your own: run a game to the moment you want, keep its checkpoint (`checkpoints/turn_NNNNNN.state` with its sidecars, or an event checkpoint, WP5.9) and add a recipe. A memory test needs the sidecars; other tests need only the `.state`. `tools/bench_validate.py` checks that starts load and that two arms' first prompts differ only where they should. The scenario starts S0 to S5 are built from power-on (`tools/build_states.py`, `build_state_s0.py`, `build_state_s5.py`) and need no earlier run.

## Paired experiments (`tools/bench_pairs.py`)

For a pre-registered comparison (WP5.8): `plan` freezes a manifest (commit, config hashes, the keys the arms differ in via `--expect-diff N`, start-file hashes, seeds, a balanced random order, the bar); `run` refuses any change to those and retries a failed job from the same start; `report` gives discordant pairs, the pooled difference, an exact stratified test and McNemar, and a verdict only when all jobs are done. The goal-tie stages ran this way. `tools/bench_audit_exp.py` shows what the prompts actually held, with an outcome-blinded audit sample.

## Probes

A probe rebuilds logged prompts byte for byte, changes one thing, samples several replies, and scores them, often by playing them through the adapter from the saved state. It is cheap and isolates the prompt, but measures a decision, not a game.

| Tool | Question |
| --- | --- |
| `probe_model.py` | Does the server take text, images and JSON schemas? |
| `probe_map.py`, `probe_vision.py` | Can the model read each map style? Does it use the screenshot? |
| `probe_knowledge.py` | How much of the game does it know with no game state? |
| `probe_score.py` | Would a points score change actions? |
| `probe_memory.py`, `probe_history.py`, `probe_sections.py` | Does a memory section change actions? |
| `probe_skillcue.py`, `probe_battleplan.py`, `probe_matchups.py`, `probe_said_pressed.py`, `probe_catch_facts.py` | Do battle or decision lines change the pick? |
| `probe_goal_menu.py`, `probe_ladder.py`, `probe_conditions.py` | Goal questions and goal conditions at a stall |
| `probe_bundle_retreat.py` | Does a bundle change where the model aims after a retreat? |

Most take `--dry-run` (counts, tokens, time) and `--json` (every prompt, reply and verdict); hosted ones take a cost cap.

## The log audit (`tools/audit_turns.py`)

Most harness faults show up in an audit, not while watching: the first one found the stall notice blind to HP changes, unreachable targets advertised for about 300 turns, and coordinates stored without their map (AGENTS.md).

```
.venv/bin/python tools/audit_turns.py digest RUN_DIR OUT_DIR --parts N [--first T] [--last T]
.venv/bin/python tools/audit_turns.py show RUN_DIR TURN [prompt|reply|facts|extra|all]
```

`digest` writes one short block per turn (position, screen, actions asked and run, result line, text seen, reasoning, memory changes, flags), following a resumed game through its earlier runs. Give each file of about 400 turns to one reader (a person or a read-only model) with the known issues, and ask for at most 15 findings marked HARNESS WRONG, UNCLEAR, MISSING or MODEL PATTERN, with turn numbers. Then verify each HARNESS WRONG claim in the record, the code or the emulator, and reproduce it on the run's checkpoint before fixing it.

## Other tools

- `python -m harness results [RUNS_DIR] [--md FILE] [--html FILE]`: each model's best game, one row per game, and a health table (skipped turns, invalid replies, notices, reflections, thinking, time, tokens) (WP5.3).
- `tools/team_spread.py RUN [--from-turn N] [--json OUT]`: levels, experience and battles per member, the share of experience going to members other than the starter, and reasoning lines about training. Members are told apart by personality and trainer id, so an evolved Pokémon stays one member.
- `python -m harness summary RUN_DIR`, `compare RUN_DIR...`: pass rates; assisted trials (hints, manual presses, pins) are left out.
- `python -m harness replay TRIAL_DIR`: replays a trial from its seed and replies (not Codex CLI trials).
- `python -m harness checkpoints RUN`: event checkpoints (new map, before a boss, badge, white-out) that make good bench starts (WP5.9).

## Practical notes

- One local model at a time fits a 12 GB GPU.
- Do not run the test suite while a local llama.cpp model generates: twice a ROCm server went bad mid-run, cause unconfirmed (AGENTS.md, Nov 29).
- A hosted model pinned to one provider (`model.provider`) is a different build from a local quantised file of the same name.
- Every hosted call's cost is logged (`extra.model_calls[].cost_usd`); check the balance before a long run.
