# LLM Plays Pokémon

A model-agnostic harness that lets an LLM play Pokémon FireRed on an in-process mGBA core. Every form of help the model gets (facts read from memory, a text map, a memory of its own, loop notices and so on) sits behind a config switch, so the same game can be played at different levels of help. The question it is built to answer is how small a model can be at each level.

The model can be local (Strata, llama.cpp), hosted (OpenRouter) or a subscription CLI (Codex). Runs are reproducible from a seed, every prompt and reply is logged, and pass/fail comes from the game's memory, never from what the model says.

The design is in `LLM Plays Pokémon Harness Spec (v0.2).md`. `AGENTS.md` is the working guide for anyone changing the code and the long record of what each feature does and what was measured.

Contents: [Layout](#layout) · [Setup](#setup) · [Running](#running) · [Model backends](#model-backends) · [Help switches](#help-switches) · [Watching](#watching-a-run) · [Operator controls](#operator-controls) · [Saves](#saves-and-resuming) · [Bench](#short-tests-from-saves-the-bench) · [Probes](#probes) · [Reading a run](#reading-a-run-for-problems) · [Story books](#stories-of-whole-games) · [Results](#results) · [Data and backups](#data-and-backups) · [Tests](#tests) · [Worktrees](#worktrees-for-long-runs)

## Layout

```
harness/core/   the turn loop, prompts, memory, logging, runs, model clients; knows nothing about Pokémon
harness/emu/    the mGBA bridge (the only code that touches the emulator)
harness/gen3/   everything that knows the game: reading memory, text, the map, pressing buttons
harness/live/   the watch window, the viewer, and the live bus a running game is shared on
harness/web/    the web viewer, console, settings page and launcher (python -m harness ui)
configs/        working configs: presets, one model each, bench arms, long games; example.toml documents every key
states/firered/ scenario start states;  states/bench/ the bench's start saves (with memory sidecars)
tips/           a library of tips (TOML) the operator can switch on
tools/          scripts run by hand: bench, model server, probes, log audit, story books, state builders
docs/           data inventory, map-part tables, probe results, design notes
tests/          unit tests and fixtures captured from the game
runs/           run output (git-ignored); never edit by hand
vendor/pret/    decompilation sources, reference only (git-ignored)
```

`harness/core` must not import from `gen3` or `emu`, and `gen3` must not import the model client or prompt code. A test enforces it. A second game would be a new adapter.

## Setup

You need Linux and Python 3.12. `uv` is not used.

1. **Virtualenv.** From the project root:

   ```
   python3 -m venv .venv
   .venv/bin/pip install Pillow cffi cached-property pygame pytest
   ```

   Always use `.venv/bin/python` and `.venv/bin/pip`; never install into the system Python. `pygame` is needed only for the watch window, the viewer and `tools/play.py`.

2. **mGBA 0.10.5 and its Python bindings**, built locally into `build/`:

   ```
   tools/build_mgba.sh
   ```

   It needs gcc, cmake, make and git. `tools/setup_mgba.md` explains the build, the patch and how to check it (`tools/check_mgba.py`). There is no system mGBA and no GUI build. Always go through `MgbaBridge` (`harness/emu/bridge.py`), never the raw bindings.

3. **The ROM.** FireRed US v1.0, game code `BPRE`, revision 0, SHA-1 `41cb23d8dccc8ebd7c649cd8fbb58eeace6e2fdc`. The harness refuses any other ROM. Put it in the project root as `Pokemon Fire Red.gba`. The name has spaces, so quote it. The committed configs say `rom_path = "../Pokemon Fire Red.gba"`, which is resolved against the config's own folder (`configs/`), so the file is found at the project root. Never copy, move, rename or modify the ROM, and never put it in `runs/` or fixtures. The tests and some tools read the path from the `POKEMON_ROM` environment variable instead:

   ```
   export POKEMON_ROM="$PWD/Pokemon Fire Red.gba"
   ```

4. **`vendor/pret/`** holds the pret decompilation (`pokefirered`, pinned to a commit, and `pokefirered-symbols`). It is reference only: clone it by hand when you need it, and never build or run anything from it. Tests that read pret skip or fail without it. The address table `harness/gen3/profiles/firered_us_v10_symbols.py` is generated from it by `tools/gen_symbols.py` (add a symbol to `tools/symbols_firered.txt`, then re-run the script).

5. **A model.** See [Model backends](#model-backends).

Check the emulator and ROM together: `.venv/bin/python tools/check_mgba.py "Pokemon Fire Red.gba" OUT_DIR`. Play by hand to compare facts with the screen: `.venv/bin/python tools/play.py --state states/firered/s2_pallet_outdoors.state`.

## Running

Everything goes through `python -m harness`, run from the project root. `-h` after any subcommand lists its flags.

### Scenarios

Scenarios start from save states in `states/firered/` and pass on a milestone read from the game's memory:

| Scenario | Starts | Passes when |
| --- | --- | --- |
| S0 `s0_new_game` | The first page of the new-game intro | The player is in the bedroom (budget 120) |
| S1 `s1_leave_home` | In the bedroom after the intro | The player is outdoors in Pallet Town |
| S2 `s2_get_starter` | Outdoors in Pallet Town | The party holds one Pokémon |
| S3 `s3_first_battle` | In Oak's lab, starter just chosen | The rival battle is over |
| S4 `s4_pokedex` | In Oak's lab after the rival battle | The Pokédex is obtained |
| S5 `s5_first_badge` | In Viridian City with the Pokédex | The Boulder Badge is obtained |
| `open_run` | In the bedroom after the intro | No pass milestone; plays until the turn budget ends |

`python -m harness scenarios [CONFIG]` lists them. `--scenario` takes the full name or the short form (`S1`, `open`).

### `run`

```
.venv/bin/python -m harness run CONFIG.toml [flags]
```

| Flag | What it does |
| --- | --- |
| `--scenario S` | Scenario (overrides `run.scenario`) |
| `--trials N` | Trials per run (overrides `run.trials`). When some but not all trials pass, extra trials run once (`run.extra_trials_on_split`) |
| `--preset NAME` | Help preset; resets every switch to it |
| `--model-name X`, `--base-url URL` | Override `model.name` and `model.base_url` |
| `--seed N` | Base seed (`run.base_seed`; trial n samples with base + n) |
| `--budget N` | Turn budget for each trial, instead of the scenario's |
| `-v` | One line per turn on the terminal |
| `--watch` | Open the watch window in its own process |
| `--serve` | Share the run on a live bus (`live.sock`, `live.json` in the run folder); no window. `harness watch` and `harness ui` attach to it |
| `--watch-speed X` | With `--watch` or `--serve`: game speed, times real time (default 2; 0 is as fast as possible) |
| `--watch-read-speed CPS` | Hold each finished text box long enough to read (default 25 characters a second; 0 turns the pauses off) |
| `--no-stream` | Read each reply whole, even when watching |
| `--resume SOURCE` | Continue from a save name, a `.state` file, a trial folder or a run folder, in a new run folder; turn numbers go on |
| `--fresh-memory` | With `--resume`: start with empty goals, entries, notes and exploration memory |
| `--story` | Also write the story of the run (see [Story of a run](#the-story-of-a-run)) |
| `--paused` | Hold before the first turn until resumed (Space in the window, or `operator DIR resume`) |
| `--changed-from FILE.json` | With `--resume`: recorded in `run.json`; the settings page writes it |

Examples:

```
.venv/bin/python -m harness scenarios
.venv/bin/python -m harness run configs/baseline_strata.toml --scenario S1 --trials 3
.venv/bin/python -m harness run configs/kb_full_explore_strata.toml --scenario open_run --budget 500 --watch --story
.venv/bin/python -m harness run configs/baseline_strata.toml --preset pixels_only --scenario S2
.venv/bin/python -m harness run configs/long_strata_qwen4_moon_menu.toml --resume runs/<run> --serve --watch-speed 0
.venv/bin/python -m harness run configs/example.toml --resume runs/<run> --fresh-memory --paused --watch
```

Run output goes to `runs/<run>/trial_N/`, with every prompt and raw reply in `turns.jsonl`, frames, checkpoints and `summary.json` beside it. A trial counts toward the pass rate unless it ended in `error` or `stopped`, was assisted, or never finished.

Exit codes: 0 done, 1 replay diverged, 2 config error, 3 unknown scenario, 4 adapter refused (wrong ROM), 5 model unreachable, 130 interrupted.

`configs/example.toml` documents every config key. The other files in `configs/` are working examples: see [Configs](#configs).

### The other subcommands

```
.venv/bin/python -m harness summary RUN_DIR             # rebuild and print summary.json
.venv/bin/python -m harness compare RUN_DIR...          # a table across runs
.venv/bin/python -m harness replay TRIAL_DIR            # re-run a trial without a model and check it against its log
.venv/bin/python -m harness results [RUNS_DIR] --out results.md --html results.html [--probes DIR] [--since YYYYMMDD]
.venv/bin/python -m harness story TRIAL_OR_RUN_DIR      # print the story a run wrote
.venv/bin/python -m harness recap TRIAL_OR_RUN_DIR [--out F.jsonl] [--turns N] [--partial] [--model CONFIG]
.venv/bin/python -m harness view TRIAL_OR_RUN_DIR       # step through a finished trial in a window
.venv/bin/python -m harness watch RUN_DIR               # window on a live run started with --serve
.venv/bin/python -m harness ui [RUNS_DIR] [--port N]    # the web viewer, console and settings page
.venv/bin/python -m harness operator RUN_DIR KIND ...   # send a command to a running trial
.venv/bin/python -m harness save SOURCE NAME [--force]  # keep a checkpoint under a name
.venv/bin/python -m harness saves [CONFIG]              # list the named saves
.venv/bin/python -m harness checkpoints RUN [--label X] [--unsaved] [--json] [--backfill]
```

- **`replay`** needs the ROM and no model. It repeats the logged presses and checks facts, results and RAM-derived fields against the log. Trials made before a code change can diverge where that change altered a result (AGENTS.md says where). Codex trials do not replay: the CLI takes no seed.
- **`results`** writes one page from the run folders: a ladder of each model's best chain, a row per chain of runs (a run and the runs resumed from it), a health table (skipped turns, notices, reflections, thinking, time, tokens), and probe scores with `--probes`. The configs named `ladder_*.toml` give every model the same help, so their rows compare.
- **`recap`** rebuilds, from a log and without any model call, the "What you did earlier" paragraphs a run with the `recap` switch would show.
- **`view`** and `watch` open a window and need a display (`DISPLAY`). `watch` attaches to a run started with `--serve` and closing it leaves the run going.
- **`checkpoints`** lists the checkpoint index across a resumed chain: what each save was kept for (interval, milestone, manual, and events such as `new_map`, `before_boss`, `badge`, `whiteout`). `--backfill` finds the moments in an old log and writes nothing.

### The web viewer, console and settings

```
.venv/bin/python -m harness ui runs
```

It serves on 127.0.0.1 only, picks a free port (`--port N` fixes it) and prints these lines, each with the session's token in the query string:

```
LLM Plays viewer: http://127.0.0.1:PORT/display?token=...
Stream layout (no controls): ...&layout=stream
OBS at 1920x1080: ...&layout=obs   (also obs-game, obs-chat; &bg=transparent)
Console: http://127.0.0.1:PORT/console?token=...
Settings and launcher: http://127.0.0.1:PORT/settings?token=...
```

Open the printed address in a browser on the same computer. Every request needs the token (query, `X-Token` header, or the cookie the first load sets). Ctrl-C stops the viewer; the run goes on.

- **Display** (`/display`): the game, party, goals, the model's thoughts and comments; pause, step, hint, save, save and stop, take control and look around.
- **Console** (`/console`): one trial in detail, live or any finished trial folder under the folder you gave (`/console?trial=PATH`). Tabs for the turn (the prompt in its parts with token estimates, the reply, thinking, feedback), game, memory, model calls, stuck status, text, operator controls and the story.
- **Settings and launcher** (`/settings`): every switch with its meaning, needs and measured prompt cost; presets as buttons; writes a new config under `configs/` (an existing name asks first); a model tab; and a launcher that starts `python -m harness run CONFIG --serve` detached, resumes from any checkpoint, and records what changed against the run it continues. "Change the live run" saves, stops and resumes with the new config.

The viewer follows a run that was started with `--serve` (or `--watch --serve`). To attach to a run started with `--watch` only: Ctrl+Q, then run the printed continue command with `--serve` added. A run with the viewer attached plays exactly like one without. `--books DIR` adds a folder of story books to the story sheet (`<runs>/.books` is always looked in).

### Configs

`configs/` is flat; the name tells the kind.

| Files | What they are |
| --- | --- |
| `example.toml` | Every key, documented |
| `baseline_strata.toml`, `kb_*.toml` | The first Strata configs: baseline help, then knowledge base, reflection, commentary, exploration |
| `ladder_*.toml`, `ladder_text_*.toml` | The model ladder: the same help for each model (`ladder_text_*` without the screenshot) |
| `long_*.toml` | Whole games resumed over many hundreds of turns |
| `parcel_*.toml`, `parcel300_*.toml` | Short experiments on the parcel errand |
| `character_12b.toml` | A run with a character sheet |
| `openrouter_*.toml` | Hosted models through OpenRouter |
| `codex_{luna,terra,sol,astra}.toml` | Whole games on the Codex CLI |
| `bench_*.toml` | Arms for the bench: `bench_12b_*`, `bench_strata_*` (local), `bench_or_*` (hosted), `bench_codex_*`; one file per condition |
| `models/KEY.toml` | Written by `tools/serve_model.py --write-config` |

An arm and its base should differ by one switch; diff the files before you report a result. The bench skips a finished (test, config file, file digest, seed), so edit a config only when you mean to change what its results were.

## Model backends

The model is set under `[model]` in the config. The client talks to the base URL given there and nothing else, and refuses a non-loopback, non-private-network URL unless `allow_remote_url = true`.

### Local: Strata

Strata is at `~/.local/bin/strata`, with models under `~/strata-models`. The ceiling model's preset:

```
strata launch --preset "Qwen Q4 128K RX6700XT" --no-tui
strata launch --stop
```

It serves on `http://127.0.0.1:8080/v1`. Check it with `.venv/bin/python tools/probe_model.py configs/baseline_strata.toml` (text, image, schema and streaming requests). `thinking = "off"` is sent as `reasoning_effort = "none"`; without it Strata thinks at its highest level. Strata ignores a JSON-schema constraint, so `json_schema` stays off. Its engine holds about 80 GB of RAM, and `earlyoom` ends it if other work pushes free memory under 10%; a restart takes one to three minutes (`model.outage_wait_s` covers that, see below). Configs: `*_strata.toml`, `bench_strata_*`, `long_strata_*`. Ollama is running on this machine and is not used.

### Local: llama.cpp through `tools/serve_model.py`

Serves one of your llama.cpp models the way your `moe` launcher does (registry `agent_models.linux.json`, read only; `tools/models_extra.json` adds models the registry lacks, such as `gemma12q4`):

```
.venv/bin/python tools/serve_model.py list
.venv/bin/python tools/serve_model.py show KEY            # the exact command and checks; starts nothing
.venv/bin/python tools/serve_model.py start KEY --write-config
.venv/bin/python tools/probe_model.py configs/models/KEY.toml     # in a second terminal
.venv/bin/python -m harness run configs/models/KEY.toml
```

It listens on port 8081 by default (`--port`), runs in the foreground until Ctrl-C, and refuses to start when another model server is running or memory is short: only one model fits at a time, so stop Strata first. `--ctx N`, `--mmproj PATH|auto|none`, and `--parallel N [--kv-unified]` (N slots, so two runs can share one server) are the other options. `tools/serve_model.md` has the details. The user's llama.cpp builds, `/mnt/models` and the archive drive are read only.

Notes from use: a ROCm `llama-server` crashed twice mid-run on image decode and once answered every request with `<unused49>` until restarted; the Vulkan build ran without fault. The client now fails a call that repeats one piece 100 times, so five such turns end the trial as `error`.

### Hosted: OpenRouter

Allowed only with `allow_remote_url = true` and `api_key_env = "OPENROUTER_API_KEY"` in `[model]` (every `openrouter_*.toml` and `bench_or_*.toml` has both). The key is in `api_key.txt` in the project root (git-ignored; the file has a label before the key). Put it in the environment of the run's own process and nowhere else; never print, log or commit it:

```
export OPENROUTER_API_KEY=$(grep -o 'sk-or-[A-Za-z0-9-]*' api_key.txt)
.venv/bin/python -m harness run configs/openrouter_haiku55.toml --budget 200
```

Every call's cost is logged (`extra.model_calls[].cost_usd`). Check the balance before a long run:

```
curl -s -H "Authorization: Bearer $OPENROUTER_API_KEY" https://openrouter.ai/api/v1/credits
```

Keep hosted runs short. `model.provider = ["Name"]` pins OpenRouter to one provider with no fallback (`bench_or_qwen4_later_base.toml` does), since the same model name on different providers is a different build. The harness sends no header or text that names you or the project.

### Subscription: Codex CLI

`model.backend = "codex_cli"` runs your own `codex exec` once per call under your ChatGPT login. It needs the `codex` CLI on the PATH (`model.codex_path` names another), `allow_remote_url = true`, and an empty `api_key_env` and `provider`. There is no key and no per-call cost (logged as 0; usage counts toward the subscription's limits).

```
.venv/bin/python -m harness run configs/codex_sol.toml --budget 200
```

Configs: `codex_{luna,terra,sol,astra}.toml` (`gpt-6-luna`, `gpt-6.1-terra`, `gpt-6.2-sol`, `gpt-6.2-astra`) and the matching `bench_codex_*.toml`. Each call runs in an empty temporary folder with a read-only sandbox, no tools, and no API key in the child's environment; the harness system prompt replaces Codex's own, and the frame goes as an image. Reasoning effort is `model.reasoning_effort`, else taken from the call's thinking level (nothing lower than "low"). The CLI adds about 5,000 prompt tokens a call, and takes no seed or temperature, so Codex trials do not replay. A usage limit comes back as a 429 error and a login problem as 401; neither is waited on. The harness has no other CLI backend.

### Leaving a run alone

For a run left overnight, set `outage_wait_s = 1800` under `[model]`. A call that fails because the server is down or restarting (connection, timeout, HTTP 5xx) is then tried again with the same seed, after growing waits, for up to that long before the turn is given up. Without it a failed call skips the turn and five skipped turns in a row end the run. Either way the game is saved after every turn, so `--resume` continues from where it stopped. Ctrl-C once finishes the turn and stops; twice stops at once.

## Help switches

A config picks a preset under `[help]` and may turn single switches on or off by name. `python -m harness ui` lists every switch with its needs and prompt cost.

| Preset | What the model gets |
| --- | --- |
| `pixels_only` | The screenshot and nothing read from memory |
| `baseline` | Screenshot, facts (location, position, party, money), on-screen text, feedback on its last presses, loop notices, notes, and plain text advanced for it |
| `full` | `baseline` plus a text map of the screen, a memory of where it has been, and menus picked by name (`menu_choice`) |
| `text_only` | `full` without the screenshot |

`menu_choice` (in `full` and `text_only`): the model picks a menu entry by its name, `{"choose": "FIGHT"}`, and the harness moves the cursor and presses A; menus are shown as a plain list. Works in battles, the bag, the party, the start menu, yes/no questions, shops and the PC. A chain of chooses (BAG, POTION, USE) runs in one act. Buttons still work. Needs `dialog_text`. `menu_choice = false` gives the buttons alone. `prompt.choice_types` (off) adds each move's type to the list; the screen shows only that of the move under the cursor.

The `notes` switch (a free notepad) is in the presets; the knowledge base replaces it, so configs that use `knowledge_base` set `notes = false`.

Opt-in switches, in no preset. "Strong" marks help that does much of the job for the model; it is tried only as its own measured condition, and a run that uses it should be reported as such.

| Switch | What it adds |
| --- | --- |
| `knowledge_base` | Goals and named memory entries the model writes itself, in place of notes |
| `reflection` | Extra calls at pauses (after a battle, at a milestone, when stuck) that ask the model to update its memory. Needs `knowledge_base` |
| `side_goals` | A second list beside the goals: things to look at on the way. Needs `knowledge_base` |
| `place_notes` | A short list of notes per place, added to one at a time and shown while the model is there. Needs `knowledge_base` and `ram_facts` |
| `commentary` | An optional comment in each reply, the model's own remarks for people watching |
| `character` | The model writes a character sheet before the first turn and comments in its voice at moments worth one. A run with a character is its own condition. Needs `commentary`, `knowledge_base` |
| `pathfinder` | `walk_to` (x, y) and `go_to` (a place by name): the harness finds the way and walks it, stopping for anything new. Go-to knows only places the player has been and goes through one exit at a time. Needs `ram_facts` or `tile_grid` |
| `walk_around` | A run of direction presses blocked on the way is walked around to where it would have ended, if that tile can be stood on and the way is short. Needs `pathfinder` |
| `explore_target` | **Strong.** One line naming where there is still something to find, as a tile to walk to. A walker that only follows the line gets through the opening of the game. Needs `exploration_map`, `pathfinder` |
| `explore_action` | **Strong.** `{"explore": true}` walks to that target. Offered only for a few turns after a stuck notice, and one walk uses it up. Bench only so far. Needs `pathfinder`, `exploration_map`, `loop_detection` |
| `claim_test` | **Strong.** After a stuck notice, a "blocked" claim becomes a closed choice whose reply item walks to what the game has not shown there yet |
| `tips` | **Strong.** Sentences of game knowledge from the person running the game (`[prompt] tips`), shown first and never cut. A tip may be `{ text = "...", places = ["Mt. Moon"] }` |
| `visit_record` | After going through a door: how many times the place was visited and what the last visit held, and the last places in order. Never says where to go. Needs `exploration_map` |
| `goal_check` | Under each goal that names coordinates, what is at them now. Needs `knowledge_base`, `ram_facts` |
| `event_log` | A short list of the moments the game's state changed, with the game's own text. Needs `ram_facts` |
| `asked_line` | The newest thing the game asked the player to do, in its words, while it still holds. Needs `ram_facts` |
| `recap` | Short recaps of earlier stretches of play, older than the turn history. Needs `knowledge_base` |
| `game_knowledge` | What the player has learned in this game (what moves did, where items came from, ways out), kept by the harness. Needs `ram_facts` |
| `intent` | One concrete step for one goal, shown every turn until the model says it is done or dropped. Needs `knowledge_base` |
| `claim_check` | Under each "blocked" or "no exit" claim in the model's notes and goals, a line of what the game showed of that place. Needs `knowledge_base`, `ram_facts` |
| `clues` | At something blocking the way, up to two earlier texts the player saw that share its rare words. Needs `dialog_text`, `action_feedback` |
| `journey` | A `go_to` trip under way: one line before the goals saying where the player was going. Needs `pathfinder`, `exploration_map` |
| `goal_review` | Each reflection must keep, finish or drop every goal with a reason; a goal kept too long without progress needs a new plan, or is set aside by the harness (`prompt.goal_review_limit`). Needs `reflection` |
| `goal_ladder` | At a stall, short closed questions about one old goal with evidence from the game's record. Not yet shown to help. Needs `knowledge_base`, `reflection`, `ram_facts`, `loop_detection`; refused with `goal_review` and `goal_menu` |
| `goal_menu` | At a stall, a closed choice: keep the goal, take one made from texts the prompt showed, or write one. No gain shown on the bench. Same needs as `goal_ladder` |
| `goal_tie` | One line tying the first goal to something reachable. Needs `exploration_map`, `knowledge_base`, `ram_facts` |
| `battle_record` | In a wild battle under a catch goal: the tally of the player's own last wild battles and its last catch. On by default when its needs are on (not in `baseline`); `false` turns it off |
| `catch_facts` | In a wild battle under a catch goal: party size, where the last catch went, and the foe's species against the party |
| `matchup_record` | At the battle menu: for each move, the effect messages the game showed after its earlier uses on this foe species |
| `said_vs_pressed` | When the reasoning named one menu entry and the presses chose another, one line saying both |
| `remedy_record` | At a heal decision: the last healing the player saw work and the last attempt that did nothing |
| `naming` | `{"type": "NAME"}` types a name on the naming screen and confirms it. Needs `dialog_text` |
| `thinking_on_demand` | The model thinks only on a turn that shows a notice or follows an invalid answer; `model.thinking_max_tokens` stops a thinking call that runs on and asks again without thinking |

Three more are named in the code and not built: `turn_summary`, `notes_review`, `grid_overlay`.

A switch controls what the model sees, nothing else: the harness always reads memory for stop events, settling, milestones and logs. The one exception is help that acts for the model (`auto_advance_text`, the pathfinder), which the loop passes to the adapter. Prompts hold no walkthrough text and no game hints beyond the tips you give.

### The model's memory (with `knowledge_base`)

- **Goals** are the model's own list. A goal it drops while rewriting the list moves to "goals set aside" (at most 8), unless the new list only rewords it. A goal the reply also sends in `done` is kept the first time and taken off the second.
- **Pinned goals** are yours: set them with P in the window or `operator ... pinned`. They stay above the model's goals until you take them off; the model's copy of a pinned goal stays where the model put it.
- **Entries** are named notes the model writes. Each may say what it rests on: `saw`, `told` or `guess`. Guesses are shown apart until the model confirms them. A cap of 200 entries applies by default: a new one past it is refused, or, with `prompt.knowledge_full = "archive"`, the entry unused longest is put away (still found by `recall` and by matching).
- **Place notes** (switch `place_notes`) are a list per place that is only added to.
- An entry that only copies the status the Facts show right now, such as current HP, is refused, and the model is told (`prompt.knowledge_restate_share`; 0 turns this off).

### Goals that stay true, and what happens when the model goes in circles

A reply may carry `"done": ["..."]` to take a finished goal off for good. With `loop_detection`, a nudge fires when the same situation recurs, and an area notice when nothing new has been met for 12 turns. When the third notice comes within 30 turns, the notice becomes an escalation: it states how many notices were ignored, how often the last 30 turns went between the same places, the actions repeated most, and the goals with their ages, and asks which goal is finished or wrong. With `reflection` it also starts a reflection built around those questions. The harness never removes a goal itself, except under `goal_review` (limit "drop") and the stall menus above, which tell the model.

The exploration text counts how often each door has been used, shows the first thing each person said next to them, and, when nothing is left to try in the current place, names other visited places that still have something untried.

### Menus as they look on screen

Menus that are a grid on screen are shown to the model as a grid, with `>` at the cursor:

```
What will CHARMANDER do?
  FIGHT    > BAG
  POKéMON    RUN
```

The bag text names the open pocket with the arrows the screen shows (`Bag pocket: < KEY ITEMS >`), and the feedback says when a press changed the pocket.

### Replies with text around the JSON

A reply that holds exactly one complete JSON answer, after a sentence or inside a code fence, is used, and the turn record is marked `reply_rescued` so strict format compliance can still be counted. A reply missing only its final `}` gets that one brace. `reply_rescue = false` under `[prompt]` gives the strict rule. A reply that asks for more than 12 presses is used up to the limit (whole actions only) and the model is told. A skipped turn says why.

### How the text map is drawn

`[prompt] map_style` picks how the text map of the screen is written. Every style holds the same tiles.

| Style | What it looks like |
| --- | --- |
| `grid` (default) | One character per tile, in rows |
| `spans` | One line per row, as runs of the same tile with their x range |
| `sparse` | The ground, and one line per rectangle of anything else. The fewest tokens |
| `rays` | `spans`, plus what lies along the four straight lines from the player, with step counts |
| `cells` | Each tile as its symbol and x |
| `compass` | `spans`, with each thing's offset from the player |

With `exploration_map` the text map also carries what the memory knows (each door's destination, each sign's text, each person's quote). Gemma 4 12B read `rays` best in `tools/probe_map.py`, so the ladder configs use it.

## The story of a run

To leave a run going overnight and come back to a short account of it, start it with `--story` (or `[story] enabled = true`). After every 50 turns (`story.interval_turns`) and at each milestone, the model that is playing is asked, between turns, to write a few plain sentences about the stretch. Entries go to `trial_N/story.md` and, with the full prompt, reply and timings, to `trial_N/story.jsonl`. The playing model never sees the story, and a run with the story on plays exactly like one without it.

```
.venv/bin/python -m harness story RUN_OR_TRIAL_DIR                     # print the story
.venv/bin/python -m harness story TRIAL_DIR --digest-only [--prompts]  # what the model would be shown; no model call
.venv/bin/python -m harness story TRIAL_DIR --rebuild CONFIG.toml      # write the story from turns.jsonl, with the model in CONFIG
    ... --out DIR                                                      #   into DIR instead of printing
    ... --write                                                        #   into the trial folder (an old story is kept aside)
```

`--rebuild` follows `resumed_from` back through earlier runs, so a game played over several runs reads as one story. `--interval N` changes the stretch length and `--partial` also writes the turns after the last whole stretch. In the watch window, S opens the story.

## Watching a run

`--watch` opens a window that shows the game, the party, the model's goals and its thoughts as it writes them. `--watch-speed X` sets the game speed (default 2, 0 for as fast as possible). `--paused` holds the run before its first turn. For a run you want to leave and come back to, use `--serve` instead and attach with `harness watch` or `harness ui` whenever you like.

When the game shows text, the DIALOGUE panel under the party row shows the conversation box by box; Tab shows every text seen in the trial with its turn. Before a finished text box is advanced, the picture is held long enough to read it (`--watch-read-speed`). The pauses never change the game. Develop and test with `SDL_VIDEODRIVER=dummy`.

### Keys in the watch window

| Key | What it does |
| --- | --- |
| Space | Pause or resume the run. It holds before the next turn |
| N | While paused: play one turn, then pause again |
| F2 | Take the controls (this pauses the run), and give them back |
| G | Edit the model's goals. Enter starts a new line, Ctrl+Enter or Ctrl+S saves, Esc cancels. Every editor (G, Shift+G, P, H, C) has a caret: arrow keys, Home and End, Ctrl+Left and Ctrl+Right for a word, Delete, Ctrl+V, and a click |
| Shift+G | Edit the model's side goals |
| P | Edit the pinned goals: goals only you can set or take off |
| H | Type a hint for the model. Ctrl+Enter sends. It is shown for the next 10 prompts (`prompt.hint_turns`); a line `turns: N` sets its own count |
| T | Tips panel: A add, E edit, Space on or off, Del remove, L the library in `tips/*.toml` |
| C | Type a testing command for the game. Enter sends; `help` lists the commands |
| I | Inspector: the last turn's exact prompt, the raw reply, each model call's numbers, the presses and the stuck detector's status |
| S | Story: the model's short account of each stretch of play |
| Tab | Detail view: the whole window shows the text in full. Tab again to leave |
| F5 | Save: a checkpoint at the end of this turn, or at once while paused |
| Ctrl+Q | Save and stop: a checkpoint, then the run ends. Once the run is over it closes the window |
| + / - | Faster / slower |
| F11 | Full screen on and off |
| Mouse wheel, PgUp / PgDn, Up / Down, Home / End | Scroll the panel under the pointer |
| [ / ] | Detail view: choose the previous or next column |
| F1 | Show the key list |
| Esc | Cancel an open editor; give the controls back while playing; otherwise close the window. The run goes on |

While you hold the controls (after F2): arrow keys are the D-pad, Z is A, X is B, Enter is START, Backspace or right Shift is SELECT. Up to 12 of your presses in a row are logged as one turn, and the model's next prompt says a human took the controls.

### Keys in the viewer (`python -m harness view`)

| Key | What it does |
| --- | --- |
| Left / Right | Previous / next turn |
| PgUp / PgDn | Ten turns back / forward |
| Home / End | First / last turn |
| A number, then Enter | Jump to that turn |
| Space | Play through, about one turn a second |
| S | Story entries written up to the turn shown |
| Tab, I, F11, [ / ], mouse wheel, F1 | As in the watch window |
| Esc | Close |

## Operator controls

Everything the windows and the web page can do also works from a shell. `RUN_OR_TRIAL_DIR` is the running trial's folder or its run folder (the newest trial).

```
.venv/bin/python -m harness operator RUN_DIR pause
.venv/bin/python -m harness operator RUN_DIR step
.venv/bin/python -m harness operator RUN_DIR resume
.venv/bin/python -m harness operator RUN_DIR press UP UP A
.venv/bin/python -m harness operator RUN_DIR release
.venv/bin/python -m harness operator RUN_DIR hint "Try the door on the left." --turns 5
.venv/bin/python -m harness operator RUN_DIR goals "Reach the next town" "Heal first"
.venv/bin/python -m harness operator RUN_DIR side_goals "Read the sign by the pond"
.venv/bin/python -m harness operator RUN_DIR set_aside "An old goal"
.venv/bin/python -m harness operator RUN_DIR pinned "Catch new kinds of creature when you meet them"
.venv/bin/python -m harness operator RUN_DIR tip "Use Potions below half HP." --places "Route 3,Mt. Moon" --turns 20
.venv/bin/python -m harness operator RUN_DIR tip_edit 2 "New text"
.venv/bin/python -m harness operator RUN_DIR tip_off 2        # also tip_on N, tip_remove N|all
.venv/bin/python -m harness operator RUN_DIR command give potion 2
.venv/bin/python -m harness operator RUN_DIR load turn_000150.state
.venv/bin/python -m harness operator RUN_DIR save my-save-name
.venv/bin/python -m harness operator RUN_DIR quit
.venv/bin/python -m harness operator RUN_DIR status
```

`press` pauses the run first; `release` ends your burst of presses, and `resume` lets the model play again. Goals take one goal per argument, at most 5. `pinned` with no text takes all pinned goals off. `quit` saves and stops the run after the turn being played, and prints how to continue. `cards`, `inspect_start`, `inspect_press` and `inspect_end` are the look-around used by the web display (a sandbox that puts the game back exactly afterwards).

### Testing commands

These change the game directly. They are for testing the harness, not for measured runs. They work only while the player stands free in the overworld; elsewhere they are refused with a message.

| Command | What it does |
| --- | --- |
| `help` | List the commands |
| `give ITEM [COUNT]` | Put an item in its bag pocket, as the game would |
| `take ITEM [COUNT\|all]` | Remove an item from the bag |
| `bag` | List the bag, pocket by pocket |
| `money [N\|+N\|-N]` | Show the money, or set it |
| `flag NAME [on\|off]` | Show a story flag, or set it |
| `var NAME [VALUE]` | Show a story variable, or set it |
| `heal` | The whole party to full HP and PP with no status |

Giving an item does not move the story by itself (the parcel in the bag does not set the scene variable the game checks); the command's answer says so when that applies.

### What counts as assisted

A trial in which a human gave a hint, a tip, pressed buttons, edited goals (pinned goals included), ran a testing command or loaded a checkpoint is marked assisted and left out of pass rates. Pausing, stepping, saving and quitting do not mark it. A run that uses a hand-edited memory or the strong switches is its own condition too.

## Saves and resuming

A run saves a checkpoint every 50 turns (`run.checkpoint_interval`), at every milestone, and at moments a later test could start from (`run.event_checkpoints`: a new map, before a boss battle, a badge, a key item, a white-out, a stall). It rewrites `checkpoints/latest.state` after every turn, so a stopped run loses at most the turn in progress.

To stop a run, press Ctrl+Q in the watch window, send `operator DIR quit`, or press Ctrl-C once in the terminal: all finish the turn being played and save it. A second Ctrl-C stops at once. However a run ends, its last lines say what is on disk and how to go on:

```
Saved through turn 1845 (trial_1/checkpoints/manual_001845.state).
To continue: .venv/bin/python -m harness run configs/kb_full_explore_strata.toml --resume runs/... --watch --story
```

```
.venv/bin/python -m harness save RUN_OR_TRIAL_DIR NAME     # keep a checkpoint under a name (in saves/)
.venv/bin/python -m harness saves                          # list the named saves
.venv/bin/python -m harness run CONFIG.toml --resume NAME  # continue from it
```

`--resume` also takes a `.state` file, a trial folder or a run folder (its newest checkpoint). The config may name a different model or different switches than the run that made the save. The model's memory (and the story, recaps and tips the operator set) comes along by default; `--fresh-memory` starts it empty. Turn numbers continue from the save. A checkpoint is a mGBA PNG state with sidecar files for the adapter, knowledge, notes and loop state beside it.

## Short tests from saves (the bench)

A full game from the bedroom takes an hour of a local model and gives one sample, and the same model with the same help can get its starter at turn 27 or at turn 176 depending on the seed. The bench tests one thing at a time from a real save, several seeds each. Each test is a save in `states/bench/` with a pass condition read from the game, fail conditions that end the trial at once, and a turn budget.

```
.venv/bin/python tools/bench.py list
.venv/bin/python tools/bench.py run configs/bench_12b_base.toml configs/bench_12b_choice.toml --group battles --seeds 3
.venv/bin/python tools/bench.py run configs/bench_strata_qwen4_chain.toml --tests B3,E7 --seed-list 1,3
.venv/bin/python tools/bench.py run configs/bench_12b_later_base.toml@H1,H2 configs/bench_12b_tip_catch.toml@H3 --seeds 3
.venv/bin/python tools/bench.py run CONFIG.toml --group stalls --seeds 3 --budget 40 --dry-run
.venv/bin/python tools/bench.py report runs/bench [--since YYYYMMDD] [--md FILE]
.venv/bin/python tools/bench.py build [--tests B4,E1]       # rebuild the saves from the runs they came from
```

- **Groups:** `battles` (B1 to B7: the lab rival, wild battles at full and low HP, the Route 22 rival, a forest trainer, Brock), `errands` (E1 to E7: carry the parcel, let go of a goal about someone who left, find the Mart, get the starter, heal, leave the city, the Oak-house stall), `skills` (H1 to H4: cure, heal, catch, swap-train), `memory` (M1, M2), `stalls` (V1, C1), `catch`, `catchn`, `tie1`, `tie2`, `tiep`, `tiectl`, `retreat`, or `all`. `bench.py list` shows each test with its conditions and budget.
- `--seeds N` plays seeds 1 to N; `--seed-list 1,3` plays only those (bench seed n is trial seed `base_seed + n`), so two bench processes can each take one seed.
- `--budget N` replaces every test's turn budget for this call (a smoke test). Such trials are tagged and never count as the full test.
- `CONFIG.toml@H1,H3` limits a config to some tests, so one base config can play them all beside one tip config per test.
- Several configs on one command play config by config; compare arms from the same seeds. Bench runs go to `runs/bench/` as ordinary run folders (every turn logged, replayable, auditable), and a stopped bench picks up where it left off: finished (test, config file and digest, seed) triples are skipped.
- `tools/bench_pairs.py plan | starts | run | report` is the paired driver for experiments: it plays arms from one immutable seeded start per (test, seed), with a manifest, an attempt ledger, a retry policy and a blocked statistical report. `tools/bench_validate.py` checks the saves of those experiments before any trial.
- Do not change a config's file after its results exist unless you want a new arm.

## Probes

Probes ask a model questions with known answers, or replay logged prompts several ways, and score the replies in the game. Each is a script in `tools/`; `--dry-run` or `-h` shows what it will do before it calls a model. Results go where `--json OUT` says.

| Tool | Question it answers |
| --- | --- |
| `probe_model.py CONFIG` | Does the server take images, a JSON schema, and streaming; how fast is it |
| `probe_map.py CONFIG --style all` | Which text-map style can a model read |
| `probe_vision.py CONFIG` | Does the model use the screenshot when text is present |
| `probe_knowledge.py CONFIG` | Does the model already know the start of the game |
| `probe_ladder.py CONFIG --resume CHECKPOINT` | Run the goal ladder once on a saved goal, outside any run |
| `probe_goal_menu.py CONFIG --n N --json OUT` | The goal menu at six stalled saves |
| `probe_skillcue.py CONFIG` | Does a cue at the battle menu make a model throw a Poké Ball |
| `probe_conditions.py` | Would goals with a machine-checked condition help |
| `probe_score.py` | Does a points score in the prompt change what a model does |
| `probe_memory.py`, `probe_history.py`, `probe_sections.py` | Does written memory, showing its last reasoning, or the long-term sections change what it does at stalls |
| `probe_battleplan.py`, `probe_matchups.py`, `probe_catch_facts.py`, `probe_said_pressed.py`, `probe_bundle_retreat.py` | Replay probes for the battle and catch switches and the memory bundle |

Probe scores can be added to the results page with `harness results --probes DIR`.

Other tools: `tools/play.py` (play by hand with live facts beside the window), `tools/build_states.py` and `tools/build_state_s0.py`/`s5.py` (rebuild scenario states from power-on), `tools/scan_map_parts.py` (which of the 425 maps are made of several parts with no walk between them; writes `docs/map_parts_firered.md`), `tools/gen_symbols.py`, `tools/gen_charmap.py`, `tools/clues_from_log.py`, `tools/learned_from_log.py`, `tools/transcript_from_log.py` (rebuild a section or index from a log), and `tools/backfill_checkpoint_index.py` (find event-save moments in an old log; writes nothing without `--write`).

## Reading a run for problems

A turn record holds the whole prompt, so a run is too long to read turn by turn. `audit_turns.py` boils it down to one short block per turn (where the player was, what the model asked for and what ran, what the harness told it, its reasoning and memory changes, and flags), split into files of a readable size:

```
.venv/bin/python tools/audit_turns.py digest runs/<run> OUT_DIR --parts 5 [--first T] [--last T]
.venv/bin/python tools/audit_turns.py show runs/<run> 1377 prompt     # also reply | facts | extra | all
```

`digest` follows a resumed run back through the runs it was resumed from, so one command covers a whole game; it writes nothing into the run. Give each part of about 400 turns to one reader and ask for findings marked HARNESS WRONG, UNCLEAR, MISSING or MODEL PATTERN with turn numbers, then check every "harness wrong" claim in the code or the emulator before acting on it. Most of what is wrong with a harness shows up here and not while watching. Write the summary into `docs/` or your own notes, not into `runs/`.

## Stories of whole games

`tools/story_book.py` turns a recorded game into a journal written by a strong model that you run by hand (the harness itself calls no cloud model for this):

```
.venv/bin/python tools/story_book.py chapters RUN_DIR --out DIR [--target-words 400] [--first T] [--last T] [--all-models]
.venv/bin/python tools/story_book.py brief --style journal --words 400 --out FILE --book DIR --chapter N
.venv/bin/python tools/story_book.py assemble DIR --out FILE.html|FILE.md [--title TEXT]
```

`chapters` follows the chain of runs, finds milestones, stalls, battles, white-outs and the model's words, splits the game into chapters, and writes `chapter_NN.md` digests. `brief` writes the whole prompt for one chapter (rules, the story so far, the digest). Give it to the model you like, save its answer as `chapter_NN.written.md`, and `assemble` joins them. The books the web UI shows live in `<runs>/.books` or a folder named with `--books`.

## Results

```
.venv/bin/python -m harness results runs --probes probes --out results.md --html results.html
```

Writes one page from the run folders: how far each model got, every game with its milestones by turn, how the model and harness behaved, and the probe scores. `--since YYYYMMDD` leaves out older runs. `run.json` records the config file name; for older runs the config column is a guess marked `~`.

## Data and backups

`runs/` is git-ignored and holds every trial of every run, game and bench alike, about 5 GB and growing. It is the project's data (and the source for any later fine-tune), so back it up; a copy-only `rsync` that never deletes works. `docs/data_inventory.md` says what is where, what one turn holds, how much exists per model, and the cautions on using it (prompt formats changed over time; terms of service per model; assisted trials; never the ROM or a key). Probe results are scattered under `probes/` in the project and its worktrees; copy those too.

## Tests

```
SDL_VIDEODRIVER=dummy .venv/bin/python -m pytest -q
```

- Tests that need the ROM or the emulator are marked `rom` and skip themselves when either is missing (set `POKEMON_ROM` if the ROM is not in the project root). Everything else must pass without them. Some tests also read `vendor/pret/`.
- Decoders (party, text, mode) are tested against RAM dumps captured from real states in `tests/fixtures/`.
- The full suite takes several minutes, and a few tests assert on speed (for example the facts read must take under 5 ms); they can flake on a loaded machine. Run the suite on its own.
- **Do not run the suite while a local model server is generating.** Both compete for the GPU and RAM; a llama.cpp run went bad twice with a test run alongside it.
- pytest processes that use pygame ignore SIGTERM (SDL turns it into a quit event); a hung one needs `kill -9`.
- Never open a real window from an automated test; use `SDL_VIDEODRIVER=dummy`.

## Worktrees for long runs

A long run reads the code as it is on disk. Merging a branch into `main` while a run is going would change code under it, so long runs and chains of resumed runs are started from a worktree fixed at one commit, and `main` stays free for merging:

```
ROOT=$PWD                                                  # the main checkout
git worktree add --detach "$ROOT/.claude/worktrees/run40" COMMIT
cd "$ROOT/.claude/worktrees/run40"
ln -s "$ROOT/Pokemon Fire Red.gba" .                      # a link to the ROM, never a copy
ln -s "$ROOT/runs" runs                                    # output lands in the shared runs/
ln -s "$ROOT/vendor" vendor                                # only for tests that read pret
export POKEMON_ROM="$PWD/Pokemon Fire Red.gba"
"$ROOT/.venv/bin/python" -m harness run configs/CONFIG.toml --resume runs/<run> --serve
```

Use the main checkout's `.venv/bin/python` from the worktree root, so the worktree's own code is imported. The configs' `../runs` and `../Pokemon Fire Red.gba` then resolve to the links. Record the commit with the run (`config.toml` in each run folder has `# harness_git_commit:`), and keep resuming a chain from the same worktree. A new worktree can start from an older commit than local `main`, so check `git log` before you rely on a fix. Named saves (`saves/`) are not shared between worktrees unless you link that folder too.
