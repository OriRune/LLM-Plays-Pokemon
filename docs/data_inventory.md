# Play data inventory (for a later fine-tune or LoRA)

Written Dec 8, 2026. The harness stays model-agnostic; training a model on this data is a separate, later project.
This file says what data exists, where, and what to watch for. Counts are from that day; re-count before use.

## Where

| What | Where | Backup |
|---|---|---|
| Every trial of every run (games, benches, bench experiments) | `runs/` (git-ignored), about 4.9 GB | `/media/orion/WD Elements/pokemon_data/runs/` |
| Probe results (several samples of one prompt, each scored in the game) | `probes/` and `.claude/worktrees/*/probes/` (about 0.5 GB, scattered) | `.../pokemon_data/probes/<worktree>/` |
| Audit reports, experiment designs and results, night logs | session scratchpad | `.../pokemon_data/notes/` |
| Bench start saves | `states/bench/` (in git) | git |

The backup is a copy-only `rsync` (it never deletes). Re-run it after new runs; it copies only what changed.

## What one turn holds (`runs/<run>/trial_N/turns.jsonl`, one JSON line per turn)

- `prompt`: the full text sent, system part first (`=== SYSTEM ===` ... then the user part).
- `frames/<turn>.png`: the screenshot (240x160; the model got it upscaled to 720x480, `prompt.upscale_png`).
- `reply_raw`: the model's reply as returned; `thinking`: its thinking where the model gives any; `attempts`: earlier rejected tries.
- `actions`, `executed`, `feedback`: what was asked, what was pressed, what the harness told the model next turn.
- `facts`, `milestones_new`, `extra.stuck` (novelty, notices), `extra.hud` (place, badges), `intervention`: the outcome signals.
- Side calls (reflections, goal menu, ladder, character, story) are logged in `extra` or their own `.jsonl` with prompt and reply.
- Each run's `config.toml` records the model, every switch, and the harness commit (`# harness_git_commit:`); `trial.json` says whether the trial was assisted (operator presses, hints, goal edits).

## How much (Dec 8, 2026)

76,690 turns in 921 trials: 33,431 from games, 43,259 from benches. 3,199 turns are in assisted trials (exclude or label them).

| Model | Turns | Trials | Game turns | Bench turns | Notes |
|---|---|---|---|---|---|
| gemma-4-12b (local) | 17,192 | 221 | 7,494 | 9,698 | weak; many stalls |
| Qwen 4 35B-A3B (local) | 16,662 | 226 | 7,316 | 9,346 | the long game to the S.S. Anne |
| qwen4-35b-a3b (hosted) | 13,002 | 118 | 0 | 13,002 | benches only |
| gemma-4-26b (hosted) | 4,055 | 49 | 550 | 3,505 | |
| gpt-6.1-terra (Codex) | 3,650 | 14 | 3,543 | 107 | strong; 5 badges |
| qwen3.8-flash-next (local) | 3,636 | 30 | 2,548 | 1,088 | |
| claude-haiku-5.5 (hosted) | 3,462 | 44 | 1,100 | 2,362 | strong |
| gpt-6.2-sol (Codex) | 3,150 | 14 | 3,038 | 112 | strongest; 5 badges, Cinnabar |
| qwen3.8-flash (hosted) | 2,999 | 37 | 1,099 | 1,900 | |
| gpt-6.2-astra (Codex) | 2,352 | 12 | 2,260 | 92 | strong; 5 badges |
| others (11 models) | 6,530 | 156 | | | qwen3.6 35B (local and hosted), gpt-6-luna, Ornith 9B, Qwen3.5 9B, Gemma E4B and 31B, others |

The Codex games are still growing (resumed Dec 8 with event checkpoints).

## Kinds of training data this supports

- **Examples to copy (supervised fine-tune):** (prompt + screenshot) -> reply, filtered to good turns: strong models' play, and turns of any model followed by progress (a milestone, new ground, a battle won) within a few turns. Not stuck loops or invalid replies.
- **Preference pairs (DPO and similar):** the probes ask the same prompt several times and score each reply in the game (e.g. `said_vs_pressed` 1,242 replies, battle matchup P1 333 calls, goal menu, skill cue, bundle retreat). Two replies to one prompt with different scores make a pair.

## Cautions

- **Prompt formats changed over time.** Filter by harness commit (in `config.toml`) or date to train on what the current harness shows.
- **Terms of service** (read Dec 8, 2026; none has a personal-use carve-out).
  - **Codex (gpt-6-*): usable.** OpenAI's terms (Jan 2026) bar only using Output "to develop models that compete with OpenAI". The user decided on Dec 8, 2026 that a private LoRA for playing this game does not compete with OpenAI, and the project stays private and unpublished.
  - **Claude (Haiku via OpenRouter): not decided.** Anthropic's API terms bar training "competing AI models". Its consumer terms (subscriptions, so a future Claude CLI backend) bar training any model. Keep these turns labelled and out until decided.
  - **Open models:** Gemma's licence allows training on its outputs (the result is a derivative under the same terms). Qwen releases are mostly Apache 2.0; check Qwen 4's model card.
  - **The game:** the screenshots are Nintendo's. That is fine privately; it would matter only if the data or a model were shared.
- **Never in the data:** the ROM, the OpenRouter key, the user's name or email. `runs/` holds none of them (checked Dec 8: no `.gba`, no key files).
- **Thinking:** the Codex models return almost no reasoning text; the reply's own `reasoning` field is the usable reasoning.
- Old trials do not replay on new code (each AGENTS.md package says where replays diverge); the logged text is what the model saw.

## Next steps when the fine-tune project starts

An exporter (`tools/export_training.py`, not built) that writes standard chat JSONL (messages with an image path) plus a metadata file, with filters: model, harness commit, assisted, valid reply, progress within N turns, place, and a held-out split by run (not by turn, so neighbouring turns do not leak across splits).
