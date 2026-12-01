# Unattended work plan, Nov 29 to 30, 2026

About 20 hours without the user. Agreed with the user on Nov 29, 2026 (evening). The orchestrator
works from this file and ticks items off in the log at the end.

## Goals, in the user's order

1. Test more models: which ones can actually play the game reliably? Slow models are allowed.
2. Keep finding and fixing harness bugs.
3. When bugs are mostly worked out and the models are tested, start on the noted features.

## Step 1: finish what is in flight

- [ ] Let the 12B target run end (`runs/20261129-192715_*`), tally it, audit it (Sonnet reader on
      `tools/audit_turns.py digest`; verify every "harness wrong" claim before acting).
- [ ] Merge WP7.16 (commit `ef7d608`, more map styles and the stronger probe) to `main`; fix the
      `PromptConfig.map_style` docstring and the misplaced `comments_in_history` docstring.
- [ ] **Map styles first, before any new run** (the user's instruction): on Gemma 12B,
      `tools/probe_map.py configs/models/gemma12q4.toml --style all --n 8 --json ...` (about 85 min).
      Pick the style by overall share right and the paired test against spans; weigh tokens.
- [ ] Screenshot use: `tools/probe_vision.py configs/models/gemma12q4.toml --json ...` (23 min) and
      `--describe`. If `conflict` follows the text nearly always and `both` is no better than `text`,
      the ladder config drops the screenshot (`text_only`-style); otherwise it stays.
- [ ] 12B with the visit record (`kb_full_explore_gemma12q4_visits.toml`, with the chosen map
      style): the one-change run after the target run.
- [ ] Fix the **ladder config**: the best map style, screenshot on or off as measured, and
      whichever of `explore_target` and `visit_record` earned their place. Every later model runs on
      this one config so the models can be compared. Thinking on demand stays, cap 2,000; if every
      reflection still hits the cap, turn thinking off for reflections only. The `next` field stays.

## Step 2: the model ladder

Each model: 200 turns from the bedroom, `base_seed` 1000, no watch window (the user agreed; `view`
replays a run afterwards), `--story`. Plus both probes per model (cheap; they give a reading score).

| Order | Model | Notes |
| --- | --- | --- |
| 1 | Gemma 4 E4B (`gemmae4b`) | the next step down |
| 2 | Gemma 4 E2B (archive drive, Q4_0 + mmproj) | only if E4B gets the starter |
| 3 | Gemma 4 26B-A4B (`gemma`) | the step up |
| 4 | Qwen3.6 35B (`qwen`) | the registry's most reliable model |
| 5 | Qwen3.8 Flash-Next on Strata | the earlier ceiling, re-run on the new harness as the reference |
| 6 | Small text-only models: **Inkling-2-Mini UD-IQ2_XXS** (`/mnt/models`; in place of Ministral, the user's choice), Ornith 1.5 9B, Qwen3.5 9B | `text_only`. Try running two games at once on the 12 GB card when two small servers fit (different ports; check VRAM first) |
| 7 | **Gemma 4 31B** (`/mnt/models/gemma-4-31B-it-Q4_K_M.gguf`; spills into system RAM) | the slow-model slot. If too slow (say under about 3 tokens a second, or a turn over about 3 minutes), use **Nemotron 3.5 Bolt 74B-A9B** instead (all three parts are on the archive drive; `/mnt/models` has only two) |

Speeds and launch settings already measured by the user (read only: `/home/orion/Documents/agent-harness`,
`agent_models.linux.json`, `probe/pi_local_models.json`, `probe/PI_LOCAL.md`, `EQ-bench/additions/`).
Use these before measuring anything again:

| Model | Writes | Notes |
| --- | --- | --- |
| Gemma 4 E4B | about 58 tok/s | 3.8 GB VRAM at 32K: two servers fit on the card |
| Gemma 4 12B QAT Q4_0 | about 37 to 40 tok/s (this project, Vulkan) | 8.6 GB VRAM |
| Gemma 4 26B-A4B | about 19 tok/s | registry key `gemma`, `ncmoe` 15, 11 GB VRAM + 9 GB RAM |
| Qwen3.6 35B-A3B | about 28 tok/s | key `qwen`, `ncmoe` 23 |
| Ornith 1.5 35B | about 26 tok/s | key `ornith35` |
| Inkling 2 Mini UD-IQ2_XXS | about 25 tok/s, reads about 357 tok/s | **not small: 8.5 GB, a mixture of experts, text only.** Needs Unsloth's build `~/.local/lib/llama-unsloth/b12588-mix-c0c3de8-rocm-gfx103X/llama-server` (ROCm, all experts on the GPU at 32K, `-ub 256`, KV q8_0); thinking through the chat template (`reasoning_effort`, "none" for off). One game at a time. The Q4_K_XL file (17.6 GB) is the fallback if IQ2 is too weak |
| Gemma 4 31B Q4_K_M | not measured | key `gemma31b`, Vulkan build b11716, 34 layers on the GPU, 16K, registered text only |
| Nemotron 3.5 Bolt 74B-A9B | not measured here | the 24 GB IQ2 file and the three-part Q4 are on the archive drive (the user was moving part 3 to `/mnt/models` on Nov 29: check all three parts are there, and that part 3 is complete at about 0.7 GB, before serving the Q4 from it); the user's EQ-bench entry runs the 24 GB file on the b11716 Vulkan build with `-ngl 99 -ncmoe 88 -t 6 -tb 12 -ctk q8_0 -ctv q8_0`, `enable_thinking` in the template kwargs, text only |

Two games at once therefore only makes sense for E4B and E2B (and the 9B text models if two fit).

Rules:

- A model that reaches `rival_battle_done` within 200 turns is resumed to 500 turns: does it reach
  Viridian City, the parcel, the Pokédex? That is what "plays reliably" means here.
- A model with over 10% skipped turns, or no milestone past `left_house`, gets one retry with a
  change that fits what the audit shows (thinking on demand, `json_schema`, a smaller prompt), then
  move on. Do not spend more than two runs on a model that flails.
- The best two models get a second seed (`base_seed` 2000). Single runs have misled us already.
- New model entries go in `tools/models_extra.json` (the user's registry is read only). A new model
  gets `tools/probe_model.py` first: text, image and JSON replies, thinking on and off.

## Step 3: bugs, throughout

- Audit after every run; fix between runs, never under a live one (side branch or wait).
- Full test suite only while no model is generating.
- Queued: (a) the malformed JSON behind all 5 skipped turns of the second 12B run
  (`"goals": ["X", "side_goals": [...`, the list never closed): see whether rescue can repair an
  unclosed list, or whether the prompt wording invites it; (b) a walk or A at a coordinate that is a
  thing in another place ("(4,1) here is a wall; in Professor Oak's Lab it is ..."); (c) why the
  target line did not get 12B to Oak (from the audit).
- Use Codex (astra, high effort) for adversarial review of any design change and for second
  opinions on hard findings.

## Step 4: features

1. **Results page** (build first, while a run is going: it reads run folders only): one table of
   every model and run with milestones by turn, skipped turns, notices, time, tokens, probe scores.
   A `python -m harness` command that writes it, so it can be regenerated.
2. The model names itself and the rival (then `Name:` and "your house" follow the save data, which
   they already do).
3. Watch-window panels for place notes and the visit record.
4. Screens still not read: the PC and its storage, the learn-move question during evolution.

## Guardrails

- Push only `main`, never `--all`. Commits use the GitHub noreply address.
- One model server at a time, except the deliberate two-small-models test. Stop Gemma before
  Strata and the other way round. Only this project's servers are mine to stop.
- The user has closed other applications; still check free RAM before a large model
  (`earlyoom` ended Strata once under memory pressure).
- Disk: the root drive had 11 GB free at the start (runs are about 7 MB per 200 turns). Check
  `df` before long runs; never write model files anywhere.
- No `sudo`. Never touch the ROM, `vendor/`, the user's registry, `/mnt/models` or the archive
  drive except to read. No cloud model calls from the harness.
- A run that floods errors is stopped, diagnosed and not retried blindly.
- Never write into run folders by hand.

## Log

Kept below as work proceeds: time, what ran, the result, what changed.

- Nov 29, 19:27: 12B target run started (`kb_full_explore_gemma12q4_target.toml`: map labels,
  look-at marks, span map, target line, thinking cap 2,000). At turn 144: `left_house` at 5, no
  starter yet.
- Nov 29, 20:38: the target run ended: 200 turns, `left_house` at 5 and nothing after (the run
  before it, without the target, got the starter at 128). The target line was shown on 159 turns
  and the model walked to that tile on 9: it was ignored, not misleading. 5 skipped turns, 11 area
  notices, 8 nudges, 4 escalations. Audit started.
- Nov 29, 20:40: merged WP7.16 (four more map styles, stronger probe) and WP5.3 (results page);
  `run.json` now records `config_file`. Six-style map test started on Gemma 12B (2,538 questions).
- Nov 29, 20:45: audit of the target run. It reached the north edge on turn 199 and was at the
  starter choice on turn 200: one turn short. The target line was noise (changed on 98 of 159
  turns, often 1 or 2 steps away, 68 turns on a dead-end pocket, never the way out because the
  north edge had not come on screen); when the edge was listed as an exit with steps (turn 198)
  the model walked there at once. Fixed: memory entries are stamped with the place their
  coordinates point at (`place_of`), not where the reflection ran. Started WP7.17: target prefers
  unused exits, then unseen sides, sticky; map header says which way y runs. Not fixed: the
  `<unused49>` runaway also happens on the Vulkan build (5 skipped turns, 4 failed reflections);
  `walk_to` a door tile enters it (the model uses door tiles as "near the house", 12 times).
- Nov 29, 21:20: merged WP7.17 (the target now names an unused way out, then an unseen side,
  then unwalked ground, then the exit toward a place with something left; sticky; the map header
  says which way y runs). A line-only walker meets Oak in 3 acts from the last run's checkpoints.
- Nov 29, 21:53: six-style map test on Gemma 12B done (423 questions a style; summary in
  `docs/probe_map_gemma12q4.txt`, every item in `probes/`, git-ignored). Share right:
  **rays 92%** [89-94], compass 85%, spans 84%, sparse 80%, grid 73%, cells 70%. Rays beats spans
  on the same questions 38 to 4 (p = 6e-8); it is the only style that answers "how many steps to
  the nearest blocked tile" (22 of 22; the others 7 to 9 of 22) and it costs about the grid's
  tokens. The next configs use `map_style = "rays"`. Screenshot test started.
- Nov 29, 22:10: screenshot test on Gemma 12B (93 questions, five conditions; summary in
  `docs/probe_vision_gemma12q4.txt`). Right: image only 90%, text only 99%, both 98%, text with a
  black picture 97%. With the screenshot of one state and the text of another, 40% of answers
  followed the image and 60% the text (indoors or outdoors: 7 image, 5 text; what is on the tile
  next to you: 0 image, 15 text). So the model can read the picture and does weigh it, but with
  the text present it adds nothing measurable; it costs 155 tokens. Decision: keep the screenshot
  for models that take pictures (cheap, and it covers screens the text does not); the user's
  example was a belief problem, not a perception one.
- Nov 29, 22:13: 12B run started with `kb_full_explore_gemma12q4_target.toml` (rays map, target
  v2, entry place stamps, retry of failed calls), no watch window.
- Nov 29, 23:13: that run ended (`runs/20261129-221331_*`, 57 minutes of model time): `left_house`
  at 3, `starter_obtained` at 42, `rival_battle_done` at 57, `reached_viridian_city` at 184. No
  skipped turn (the retry of failed calls worked), 9 nudges, 3 area notices, 3 escalations; 9 of 13
  reflections still cut at the 2,000 thinking cap. The furthest any Gemma run has got, and the
  first with the rays map and the rebuilt target. By the ladder rule it is resumed for 300 more
  turns (`runs/20261129-231317_*`, to turn 500). Audit of the first 200 turns started.
- Nov 29, 23:35: audit of the first 200 turns. The target line carried the model: "north edge, 3
  steps" at turn 36 was walked at 37 (Oak's scene), and "north edge, 8 steps" at 107 was walked at
  108 (Route 1). Where the turns went between the rival battle (57) and Viridian (184): about 41
  in a lab door loop (turns 59 to 98, still looking for "Oak's house next door"), about 34 in
  battles on Route 1. Reported faults, being checked (WP7.18): the target did not name the unused
  north edge on turns 59 to 89 although the exits list did; on Route 1 it named "the south side
  not seen" (back toward Pallet Town) for turns 163 to 180. Core, to fix when no run is live: a
  copied "[in Pallet Town]" tag is not stripped from goals; with no goals left (the model sent the
  same text in `goals` and `done`) nothing asks for new ones. Model patterns: one A per battle turn
  until turn 156, fought at 1 HP with a Potion in the bag, 9 of 13 reflections cut at the cap.
- Nov 30, 01:03: the 12B run reached turn 500 (`runs/20261129-231317_*`): `parcel_obtained` at 310,
  then 190 turns inside Viridian City (city 90 turns, Mart 87, Pokémon Center 78, house 20, school
  19) without heading back to Pallet Town. 1 skipped turn (the `<unused49>` runaway outlasting the
  60 s of retries), 17 area notices, 12 nudges, 7 escalations. Audit of turns 201 to 500 started.
- Nov 30, 01:15: merged WP7.18 (the target's timeout counts only acts where it is shown; a stop is
  forgotten once its scene has played; sides the player came in by come last: replayed over the
  run, the line names the north edge on 19 of 19 town turns of 59 to 89, logged 0, and the north
  side on 12 of 12 Route 1 turns of 163 to 180, logged 0), a copied "[in Place]" tag is stripped
  from goals, an empty goals list asks for a goal, and the results page matches the map probe to
  its model. Full suite: 2,982 passed. The ladder decision: every model runs the help that took 12B
  to Viridian (`configs/ladder_*.toml`); the visit record is left out (untested with a model) and
  becomes a side run on a second seed.
- Nov 30, 01:18: ladder run 1 started: Gemma 4 E4B (`configs/ladder_gemmae4b.toml`), about 6 s a turn.
- Nov 30, 01:40: E4B run 1 ended (`runs/20261130-011818_*`, about 5 s a turn): `left_house` at 10 and
  nothing more. Pallet Town 119 turns, house 1F 60, rival's house 19; 21 nudges, 14 area notices,
  11 escalations, no skipped turn. The target line was shown on all 200 turns and walked to 3
  times; `walk_to [4,7]` was sent 34 times and a single RIGHT 35 times. By the ladder rule: one
  retry, with thinking on every play call.
- Nov 30, 01:40: audit of 12B turns 201 to 500, each claim checked in the log. Why it stalled after
  the parcel: (1) its goal "Deliver Oak's Parcel to Professor Oak" was deleted at turn 311 because
  the reply sent it in both `goals` and `done`; (2) both memory writes of the clerk's request were
  refused as restatements (20 number-free refusals across the Gemma runs, none a status copy);
  (3) ground behind the old man was offered as a target and three walks were stopped there;
  (4) the door-repeat note named only the place just left; (5) 19 turns in PC menus with no text.
- Nov 30, 01:40 to 03:55: LOST TIME. My wait-for-the-run loop used `pgrep -f "harness run"`, which
  matched its own command line and never ended; nothing ran for 2 h 15 min until the check-in.
  Waiters now grep the run's log instead.
- Nov 30, 04:05: merged and pushed (3,017 passed): a goal sent in both `goals` and `done` is kept
  and the model told; a write with no number is never a restatement; WP2.16 (the PC's menus are
  read; boxes are not); WP7.19 (a stop met twice holds until story progress, the target and the
  untried lists leave out what lies past a stop, the door note names both places, another place
  with an unused way out is preferred).
- Nov 30, 04:06: E4B run 2 started (`configs/ladder_gemmae4b_think.toml`, `runs/20261130-040555_*`);
  audit of run 1 started.
- Nov 30, 04:25: audit of E4B run 1: no harness fault found. (4,7) is the sign "RED's house" beside
  its own door; the model read it about 39 times, took it for another building and wrote "Professor
  Oak: next door to RED's house". The target named the lab door (16,13) on about 100 prompts and
  was never walked to. Missing feedback, queued as WP7.21 after WP7.20 (same files): a walk that
  ends beside its tile does not say what the tile is; a sign read again gets no "same text as the
  last N times" note, as people do. Not done on purpose: linking "RED's house" to "your house"
  would be a hint. WP7.20 (walks plan around stops and unloaded objects) delegated.
- Nov 30, 04:48: E4B run 2 (thinking on every call) ended: `left_house` at 12 and nothing more; 215
  thinking calls, none cut, 11 s a turn, no skipped turn. E4B is below the line with this help;
  E2B is not run (the rule: only if E4B gets the starter), and the two-games-at-once test is
  dropped with it. Merged and pushed WP7.20 (walks plan around stops and around people not yet
  loaded) and WP7.21 (what a walk ended beside; signs read again): 3,040 passed.
- Nov 30, 04:58: E4B map and vision probes started; after them the server changes to Gemma 4
  26B-A4B and ladder run 3 starts (`configs/ladder_gemma26b.toml`).
- Nov 30, 04:56: ladder run 3 started: Gemma 4 26B-A4B (`runs/20261130-045610_*`), about 20 s a
  turn. The E4B probes did not run (my script did not set POKEMON_ROM); they are redone when a
  server change next passes E4B. Text-only ladder configs written (`configs/ladder_text_*.toml`).
- Nov 30, 07:02: ladder run 3 ended, Gemma 4 26B-A4B (`runs/20261130-045610_*`, about 21 s a call):
  `left_house` at 4 and nothing more; no skipped turn. Pallet Town 91 turns, Oak's lab 82 (empty
  before Oak's scene). Audit: lost mainly by the model, which walked to the target on 6 of 131
  lines and held "Oak is next door" all run (12B got the starter because it walked to (10,2) by
  itself and saw the edge). Harness faults on top, as read from the log and to be confirmed by
  WP7.22 before fixing: the "north side not seen" target was dropped at turn 173 for "ground not
  walked" (a timeout punishing a target the model only ignored), and in the lab the line changed
  from the town's north to the rival's house; at (12,6) the line named a tile 3 steps away when 1
  step north would have shown the edge; 12 turns of UP x4 into a sign that walk_around does not
  handle. Not resumed (no rival battle). WP7.22 delegated.
- Nov 30, 07:05: ladder run 4 started: Qwen3.6 35B-A3B (`configs/ladder_qwen.toml`).
- Nov 30, 08:15: ladder run 4 ended, Qwen3.6 35B-A3B (`runs/20261130-070337_*`, about 18 s a turn):
  `left_house` at 3, `starter_obtained` at 28, `rival_battle_done` at 39 (12B: 42 and 57), then
  Route 1 for 97 turns and Pallet Town for 57 without reaching Viridian City. No skipped turn.
- Nov 30, 08:30: merged and pushed WP7.22 (all three 26B audit claims confirmed by replay: a target
  that times out is kept unless something as good is left; the side target may be 1 step away;
  a sign already read is walked around): 3,052 passed. Qwen resumed for 300 more turns on the new
  code; audit of its first 200 started.
- Nov 30, 08:50: audit of Qwen3.6 35B turns 1 to 200. It had found the way north on Route 1 (turn
  134) and turned back on purpose for its own goal "Return to Pallet Town to get the Pokédex",
  then retreated at 1 HP to look for a Pokémon Center in Pallet Town. Confirmed in the log and
  fixed on the side branch (merge after the run): at turns 155 and 166 `done` named old goals and
  the rewording match took the reply's own new goals off, leaving no goal for turns 167 to 185;
  now a goal the same reply wrote is never taken off by its `done`. Being reproduced by WP7.23
  before fixing: a "north side" viewing tile kept for 50 turns after the player had passed it;
  a west-side target after the ledge jumps; no direction word on the side line; a detour refused
  for length does not name `walk_to`. 7 of 10 reflections were cut at the thinking cap.
- Nov 30, 09:30: the resumed Qwen run was at turn 322 with no new milestone, going between Route 1
  and Pallet Town on code without the goal fix or WP7.23, so I stopped it with a save
  (`runs/20261130-082902_*`, operator quit). Merged and pushed both (3,060 passed). WP7.23
  confirmed by replay: the stale viewing tile and the west-side target were faults (fixed); the
  lab's "ground not walked" patch is real. Resumed from turn 322 for 178 turns on the fixed code.
- Nov 30, 11:00: Qwen3.6 35B on the fixed code (`runs/20261130-093757_*`, turns 323 to 500, 97 min):
  `reached_viridian_city` at 466. Audit of those turns given to a reader. Server changed to
  Ornith 1.5 9B; text-only run started (`configs/ladder_text_ornith9b.toml`,
  `runs/20261130-105846_*`, 200 turns, seed 1000).
- Nov 30, 11:50: Qwen audit (323 to 500): goal fix held; five claims, three real target faults fixed
  in WP7.24 (room sides, "elsewhere" order, held targets), merged, 3,071 passed. Ornith 1.5 9B text
  only, 200 turns in 37 min: starter 92, rival 107, Viridian City 155 (fastest yet). Resumed to 500
  on the new code (`ornith_run2.log`); audit of its first 200 turns with a reader.
- Nov 30, 13:30: Ornith 9B resumed to 500 (`runs/20261130-114501_*`, 88 min): no new milestone, 300
  turns in Viridian City, 14 skipped. Audit: the Mart door (36,19) was never on screen; the target
  named the north side at (29,16)/(32,14)/(33,14), 9 steps east, on 75 lines and none was followed
  (5 of 295 lines followed in all); goals were local errands (the old man, a house door); 17 of 26
  reflections cut at the thinking cap. 11 of the 14 skips were whole replies missing the last `}`:
  reply rescue now closes those (core, merged, 3,077 passed). Qwen3.5 9B text only started.
- Nov 30, 14:40: Qwen3.5 9B text only (`runs/20261130-132436_*`, 200 turns, 6 s a turn): starter at
  18 (it stepped on the north edge on the way to a sign coordinate carried over from the house),
  15 turns on the naming screen ("AAAAAAAAAM"), rival battle at 78 to 91 (lost), then the lab and
  Pallet Town to 200 following goals whose coordinates belonged to another place. Target followed
  on 1 of 54 town turns. No harness fault confirmed; two things given to an agent (WP7.25): the
  unused north edge timed out in favour of a house door after 25 shown acts, and the naming screen's
  feedback is "the screen changed". Not resumed (lost time is better spent on Inkling, which
  runs at 25 s a turn: `runs/20261130-142004_*`, due about 15:45).
- Nov 30, 16:50: Inkling text only (`runs/20261130-142004_*`, 200 turns in 2 h 25 min, about 40 s a
  turn): `left_house` 10, `starter_obtained` 181, 28 skipped (26 truncated: it thinks although
  thinking is off in the request, and the thinking uses the 500-token limit). Not a fair run; a
  retry needs `max_tokens` raised. WP7.25 merged (edge before door; naming screen feedback).
- Nov 30, 17:40: speed checks, text only with the ladder's help. Gemma 4 31B Q4_K_M
  (`configs/ladder_text_gemma31b.toml`, `runs/20261130-165949_*`): 20 turns, no skipped turn, median
  53 s a turn (2.8 tokens/s generating), `left_house` at 4; about 3 hours per 200 turns. Nemotron
  3.5 Bolt (`configs/ladder_text_nemotronbolt.toml`, `runs/20261130-172141_*`): 15 turns, no skipped
  turn, median 32 s, `left_house` at 3; resumed to turn 200 with the story on
  (`bolt_run2.log`), live when this was written, due about 20:00. Results page:
  `docs/results_2026-11-30.md`.

## Where things stand (Nov 30, 17:40)

Same help and seed for every model (`ladder_*.toml`; text-only models get no screenshot).

| model | pictures | furthest | turns played | s/turn |
| --- | --- | --- | --- | --- |
| Gemma 4 12B QAT Q4_0 | yes | parcel at 310 | 500 | about 20 |
| Ornith 1.5 9B | no | Viridian City at 155 | 500 | 7 to 10 |
| Qwen3.6 35B-A3B | yes | Viridian City at 466 | 500 | 17 |
| Qwen3.5 9B | no | rival battle at 91 (lost) | 200 | 6 |
| Inkling-2-Mini IQ2_XXS | no | starter at 181 (unfair: 26 replies cut by its own thinking) | 200 | 40 |
| Gemma 4 26B-A4B | yes | left house | 200 | 21 |
| Gemma 4 E4B | yes | left house | 200 x 2 | 5 and 11 |
| Gemma 4 31B | no | speed check only | 20 | 53 |
| Nemotron 3.5 Bolt | no | running | 15+ | 32 |

No model plays reliably yet. Every model past the starter stalls on its own goals, not on the
controls: a goal written early is kept for 50 to 150 turns against the evidence, coordinates are
carried from one place into another, and the target line is followed on 1 to 25% of the turns it
is shown (it led every model that did follow it). Reflections are cut at the 2,000-token thinking
cap more often than not, so the step meant to revise goals rarely finishes.

Merged today after the morning's work: WP7.24 (rooms have no unseen sides; "elsewhere" ordered by
what a place has left; target line only while free), reply rescue for a missing final brace, WP7.25
(an edge never gives way to a door; naming screen feedback). Suite: 3,088 passed.

Not done: the 12B re-run from the parcel on the fixed code; seed 2000 for the best two; E4B and
other models' map and vision probes; a fair Inkling run (`max_tokens` 1500 or more); resuming
Qwen3.5 9B. Open: `walk_to` onto a door tile enters it; reflections cut at the thinking cap;
goals that keep coordinates of another place; battle habits (one press a turn, no healing).

Suggested next, for the user to decide: (1) make the reflection finish (thinking off for
reflections, or a higher cap) since goal revision is what every stall waits on; (2) show the target
line where the goals are, or let a goal be tied to it, since models follow goals and not the line;
(3) the 12B from the parcel.

## Evening of Nov 30: the user's three decisions

The user is back and decided: (1) try reflections with thinking off and with a larger thinking
cap, and compare; (2) show the target line with the goals; (3) run the 12B from the parcel.

- 18:30: Nemotron 3.5 Bolt stopped by operator quit at turn 60 with a save
  (`runs/20261130-173657_*`, `manual_000060.state`): `left_house` at 3 and nothing more, no skipped
  turn, 66 s a turn on average (median 30; reflections and thinking turns take minutes). Stopped to
  free the one model slot for the decided work; it can be resumed with the line its log gives.
- `prompt.target_with_goals` (core, off by default, merged, 3,089 passed): the target line becomes
  the last line of "Your goals", words unchanged.
- Four arms from the 12B's parcel save (`milestone_parcel_obtained.state`, turn 310, same seed), 190
  turns each, run one after another by `parcel_chain.sh` in the scratchpad:
  `configs/parcel_12b_control.toml` (fixes alone), `_reflect_plain.toml` (reflections without
  thinking), `_cap6000.toml` (cap 6,000), `_goals_target.toml` (target with the goals). Compare:
  `pokedex_obtained` and the turn, reflections finished vs cut, whether a goal about the parcel is
  written and kept, target lines followed. One game per arm: a difference between arms can be
  chance, so read the logs, not only the milestone.
- 18:50: the user agreed to the next steps (get the next step into the goals; make reflections
  finish; check goals against the map; keep what the game asked; battle help; repeated trials) and
  offered $4.83 of OpenRouter credit, for hosted models and for games run beside the local one.
  Rule 9 in AGENTS.md now carries that exception. Prices read from OpenRouter's model list:
  Claude Haiku 5.5 and GPT-6 Luna $0.10 / $0.50 per million tokens in / out. Balance confirmed
  $4.83. Both probed (text, image, JSON, thinking on and off, cost reported per call).
- Side branch `orch` (not merged while the 12B chain runs on `main`): the core half of two new
  opt-in switches, `goal_check` (under each goal, what the adapter's `spot_of` says is at its
  coordinates now) and `event_log` (`Observation.events_text`: the moments the game's state
  changed, with the game's text), and `cost_usd` in each model call's log. Agents: WP7.26
  (`spot_of`), WP7.27 (the event log), both based on `orch`.
- 18:55: Haiku 5.5 and Luna started from the `orch` worktree (ladder help with the screenshot,
  seed 1000, 200 turns, `configs/openrouter_*.toml` there), about 2 s a turn, $0.0006 and $0.0004 a
  turn.
- 19:15: hosted results, ladder help with the screenshot, seed 1000. Claude Haiku 5.5: starter 25,
  rival 32, Viridian City 52, parcel 107, Pokédex 121, Pewter City 379, Boulder Badge 454 (500
  turns, no skipped turn in the first 200; `runs/20261130-185513_anthropic-*` and its resume).
  GPT-6 Luna: starter 30, rival 39, Viridian City 73, parcel 110, Pokédex 121, then nothing more to
  500 (`runs/20261130-185513_openai-*`). Spent $0.61 of $4.83 in all.
- The user's point: a larger model may simply know the game. Checked two ways. (1) In the logs,
  Haiku wrote the goal "head north to Viridian City via Route 1" at turn 25 and "toward Viridian
  Forest / Pewter City" at turn 52, before the game had named any of them; Luna wrote "toward
  Viridian City" at turn 47 (first named in a prompt at 74). (2) `tools/probe_knowledge.py` (on
  `orch`): twelve questions on the first hour, no game state. Luna 11 of 12, Haiku 10, Gemma 4 31B
  7, local Gemma 4 12B 6, Qwen3.6 35B 5, Gemma 4 26B 5 (answers in `probes/probe_knowledge_*.json`;
  hosted Inkling gave empty answers, not measured). Every model knows Oak's lab, Route 1, Brock and
  the Boulder Badge; only Haiku and Luna know the parcel (the others say the clerk gives a free
  Poké Ball or Potion) and the old man. So the hosted models' lead mixes knowledge with skill, and
  the parcel is exactly where knowledge runs out for the small ones: the event log is aimed there.
- Audit of the hosted runs' first 200 turns: no goal kept 50+ turns against evidence, no
  coordinate carried to another place, 0 skipped; target followed on about 34% of lines (not what
  sets them apart); the parcel goal written on the turn of the scene. New harness findings past the
  parcel, not yet verified: the school blackboard menu is unread ("a screen the harness cannot
  read"); a walk that ends beside its target reports "no way on was found" after arriving; on Route
  2 a sign past the map edge is drawn in the map rows and Luna walked into Viridian City three
  times for it; a target "143 steps" away that is 5 tiles off on the map; a reworded goal keeps the
  stamp of the goal it reworded.
- WP7.26 (`spot_of`) and WP7.27 (event log) merged into `orch`. Six hosted runs started from
  `orch` at 19:17, 200 turns each: Qwen3.6 35B and Gemma 4 26B, each with the ladder's help and
  with `goal_check` + `event_log` + `target_with_goals` added; Haiku 5.5 with `baseline` and with
  `pixels_only`.
- 19:28: six hosted runs, 200 turns, seed 1000. Haiku 5.5 by help level: ladder help Pokédex at
  121; `baseline` left_house 38, starter 98, rival 105; `pixels_only` no milestone (never left the
  bedroom floor). Qwen3.6 35B hosted, ladder help: starter 27, rival 38 (local: 28, 39), Viridian
  City 99, parcel 146; with `goal_check` + `event_log` + `target_with_goals`: 33, 45, Viridian City
  195. Gemma 4 26B hosted: left_house only in both arms, as locally.
- Audit of the first runs with the new switches: 17 of 17 goal notes checked were true; no
  reasoning quoted a note or the event log; the target under the goals was followed as often as at
  the end of the explored text (6 exact walks against 9) and never taken for a goal. The slower
  Qwen arm was the model's own 91-turn "Use Potion" goal with about 25 wrong presses in the start
  menu, not the new text. Defects given to WP7.28 (note omits "talked to" off screen; third
  coordinate dropped; note leads with the wrong place; look-at tiles have no checked state; event
  log spends its room on history). WP2.17 has the faults the strong models met past the parcel.
- 19:42: second batch. Qwen3.6 35B hosted by seed, without / with the new switches: seed 1000
  starter 27 / 33, Viridian City 99 / 195; seed 2000 starter 176 / 149, no Viridian City in
  either; seed 3000 starter 42 / 20, Viridian City none / 150. The spread between seeds (starter at
  27 or at 176 with the same help) is far larger than any difference between the arms: the
  switches are neutral within noise, and one game per arm says nothing. Resumed from the base
  run's turn-200 save (parcel held, goal "Deliver Oak's Parcel" already written): Pokédex at 218
  without the event log and at 236 with it. So a hosted Qwen3.6 35B reaches the Pokédex in about
  220 turns on today's code.
- 12B control arm from the parcel save (`runs/20261130-183432_*`, 190 turns): no milestone; all 10
  reflections cut at the 2,000 cap; "parcel" in none of its replies. The save was taken on the
  turn of the scene and a resume does not carry the text just seen, so no prompt of the arm ever
  held the clerk's request, only "Oak's Parcel x1" in the bag line. All four arms share that
  handicap: they compare how reflections end, not whether the parcel is carried back.
- OpenRouter: $2.16 spent, $2.67 left. No more hosted runs without a reason worth the money.
- 20:20: on `orch`, merged and tested (588 targeted tests): WP7.28 (goal notes lead with the place
  the goal is about and carry the talk count and first words of someone off screen, up to four
  coordinates, a count for look-at tiles; the event log ranks requests and held items over
  history, creates no "left your house" line, and a lost battle names the foe and who fainted),
  the loop passing a goal's place to `spot_of`, and WP2.17 (the school blackboard is a grid
  `multichoice` and the wall town map `town_map`; a walk to a person who steps away follows them
  and the press after it runs; the map says which rows are the next place; the target line says
  "141 steps from here (north of you, though only 9 tiles away)"; a walk through a door says
  "went through it into X"; Cut trees, rocks and boulders off screen block walks; the white-out
  from poison and Brock's long speech are read). `main` stays as it is until the local chain's
  third arm ends; the fourth arm is dropped for a 12B run from the turn-300 save, before the Mart.
- 20:30: 12B arm 2, reflections without thinking (`runs/20261130-193903_*`): no milestone, 11
  reflections, none cut or failed, median 17 s each; 50 min of model time against 63 for the
  control. Correction to what I wrote earlier: in the control all 10 reflections were cut at the
  2,000 cap and all 10 still ran, because a cut call is asked again with thinking off; "cut" never
  meant "no reflection". So at this cap thinking in reflections buys nothing and costs about 75 s
  each. In both arms the reflections wrote local errands ("Talk to the person at (0,19)",
  "Explore Viridian City", "Check the small tree at (11,24)"). Arm 3 (cap 6,000) is playing.
