# Overnight plan, Dec 3 to 4, 2026

The GPU is ours until about 17:00 on Dec 4. Everything runs locally; no hosted model is called (the user
wants hosted spending kept small). All runs except the first come from `.claude/worktrees/run7`, pinned at
the commit that adds this file, so merges into `orch` overnight change nothing under a run. One driver
script runs the steps in order and logs to the scratchpad's `overnight/driver.log`; an hourly check reads
it, starts the audits, and reports.

| When (about) | Step | Model | What it answers |
| --- | --- | --- | --- |
| until 22:30 | 12B H3G, goal and goal + catch tip, 3 seeds (from `run4`, already running) | Gemma 4 12B | Does a goal make the 12B catch, as it did Qwen3.8 Flash? |
| 22:30 | Full test suite on `orch`; push `main` if it passes (by hand, after reading it) | none | |
| 22:45 | Goal-conditions probe, step 2 (`docs/probe_conditions_prep.md`) | 12B | Can the 12B write goals with conditions the harness checks? |
| 23:15 | Character run, 100 turns, Pewter Gym save with fresh memory (`configs/character_12b.toml`) | 12B | The local model's voice beside Haiku's and Gemma 26B's |
| 23:50 to about 03:30 | The 12B's own long game resumed at turn 3537 in Mt. Moon B2F (`configs/long_12b_later.toml`), up to 500 turns | 12B | Does it get out of Mt. Moon with map parts (WP7.43, WP7.45), trainer names (WP7.44) and the Qwen audit fixes (WP7.42)? |
| about 03:30 | Stop llama-server, start Strata (`strata launch --preset "Qwen Q4 128K RX6700XT" --no-tui`) | | |
| until about 10:15 | Skills tests, seed by seed: H3 and H4 with their tip, H3G and H4G with goal and tip (`configs/bench_strata_qwen_tip_{catch,swap}.toml`) | Qwen3.8 Flash-Next (local) | Does the local Flash-Next take the hint, as in the user's earlier swap-train test, and how does it compare with hosted Qwen3.8 Flash and the 12B? |
| until 16:40 | Longer history, arm 1: E7 (the Oak-house stall) with 10 against 50 turns of history, seed by seed (`configs/bench_strata_qwen_chain.toml`, `_hist50.toml`) | Flash-Next | Does a longer list of recent turns help a stalled goal? A first look only: 3 seeds at most |
| 16:40 | Stop everything, stop Strata | | GPU free by 17:00 |

Notes:
- The 12B's swap-training trials were stopped on Dec 3 by the user's decision: the catch tip gave no catch
  (0/3, no ball thrown), so a harder technique from a tip was not worth the GPU time. H4 tip and H4G are not
  run for the 12B.
- Flash-Next runs with thinking only on demand (notices and retries), like the 12B arms; the hosted Qwen3.8
  Flash arms used thinking at "medium" on every call, so the local and hosted Qwen arms differ in that too.
- Each model's runs are audited by read-only agents after they finish (harness faults only, each verified
  before a fix), per the standing rule.
