# LLM Plays Pokémon: Harness Spec (v0.1)

Nov 23, 2026 · @Rune

## Summary

The harness lets a local model play a Gen 3 Pokémon game on mGBA, with every form of help behind a switch. That lets the experiment measure how small a model can go at each level of help. Version 1 targets FireRed, gives the model a screenshot plus RAM-derived facts each turn, and runs unattended.

| Decision | Choice | Status |
| --- | --- | --- |
| Games in scope | Gen 3 only: Ruby, Sapphire, Emerald, FireRed, LeafGreen | Decided |
| Observation | Screenshot and RAM state together | Decided |
| Autonomy | Fully autonomous; a human may step in when it is fully stuck | Decided |
| Guides | None in the prompt; the model learns as it goes | Decided |
| Hardware | Radeon RX 6700 XT, 12 GB VRAM | Decided |
| Largest model | Qwen3.8-Flash-Next through Strata, about 20 tokens/s | Decided |
| First game | FireRed, US v1.0 | Proposed |
| Emulator | mGBA with the mGBA-http bridge | Proposed |
| Language | Python | Proposed |
| Start point | Save state after the intro | Proposed |

Rows marked Proposed are defaults I chose. Change any of them and the sections below follow.

## Goals and non-goals

Version 1 is done when one command runs a fixed scenario unattended and writes a result that can be compared across models.

Goals:

- Run a local model through a Gen 3 game for hours without supervision, with every turn logged.
- Put each form of help behind a config switch, so runs at different help levels compare cleanly.
- Swap models by changing one config value.
- Start runs from fixed save states and detect milestones from RAM.
- Keep all game knowledge in one adapter, so a second Gen 3 game is a new profile and not a rewrite.

Non-goals for version 1:

- Games outside Gen 3, or emulators other than mGBA.
- Beating the game. The first badge is the stretch target.
- Fine-tuning or training a model.
- A pathfinder, exploration map or tile grid. These come in later phases.
- A live dashboard. Logs on disk are enough to start.
- Walkthrough or strategy text in the prompt.

## Architecture

The harness has one boundary that matters: a generic core that knows nothing about Pokémon, and a Gen 3 adapter that knows nothing about models. Supporting another game family later means writing another adapter.

&#91;embedded content: harness architecture · generic core, Gen 3 adapter, and what each talks to\]

The core asks the adapter for an observation and hands it actions. Only the adapter talks to the emulator bridge, and only the model client talks to the model server.

**Adapter interface.** The core calls five methods and nothing else:

| Method | Returns |
| --- | --- |
| `observe()` | Screenshot, facts and game mode |
| `act(presses)` | Presses executed, stop event and feedback line |
| `fingerprint()` | A value the stuck detector compares between turns |
| `milestones()` | Milestones reached so far |
| `prompt_text()` | Game-specific rules and what each button does |

**ROM profiles.** Inside the adapter, each supported ROM has a profile: game code, checksum, address table, map names and scenario save states. FireRed is the only profile in version 1. Ruby and Sapphire will need the most care later, because they keep save data at fixed addresses and the other three do not.

**Do not generalise further yet.** The boundary is a guess drawn from one game. Phase 8 adds a second ROM to show where it is wrong.

## Emulator bridge

The harness talks to mGBA through [mGBA-http](https://github.com/nikouu/mGBA-http/), a small server plus a Lua script that exposes mGBA's scripting API over HTTP on localhost. All calls sit behind one `Bridge` class, so another bridge can replace it without touching the rest.

| Need | mGBA-http call | Note |
| --- | --- | --- |
| Press buttons | `/mgba-http/button/tap`, `/mgba-http/button/hold` | `hold` takes a duration in frames |
| Read memory | `/core/read8`, `/core/read16`, `/core/read32`, `/core/readrange` | Use `readrange` for whole structs |
| Screenshot | `/core/screenshot` | Writes a PNG to a path; the harness reads the file back |
| Save and load state | `/core/savestatefile`, `/core/loadstatefile` | Fixed starts and checkpoints |
| Identify the ROM | `/core/getgamecode`, `/core/checksum` | Refuse to run on an unknown ROM |
| Count frames | `/core/currentFrame` | Used to wait a set number of frames |
| Reset | `/coreadapter/reset` |  |

Calls are from the [mGBA-http API documentation](https://worker-github.zxx930427.workers.dev/nikouu/mGBA-http/blob/main/docs/ApiDocumentation.md).

Constraints:

- **No pause call is documented.** The emulator keeps running while the model thinks. That is harmless in Gen 3, where nothing times out in the overworld, menus or battles.
- **HTTP latency.** The project's [design notes](https://github.com/nikouu/mGBA-http/blob/main/docs/Design.md) call it unsuitable for frame-sensitive input. Pokémon needs presses, not frame-perfect timing, so this is acceptable.
- **Settling.** After each press the bridge waits a fixed number of frames, then polls state until two reads match, with a cap. Only then does the next press or the next observation happen.

Fallback: if latency or the screenshot round trip through disk is too slow, replace mGBA-http with a custom Lua socket script. The `Bridge` interface stays the same.

## Observation

Each turn the model gets one screenshot and one block of text facts read from RAM. Either can be switched off.

**Screenshot.** The native frame is 240×160. The harness upscales it 3× with nearest-neighbour to 720×480 before sending, since small vision models read enlarged pixel art better. A coordinate grid overlay is available as a switch and is off by default.

**Facts from RAM, version 1:**

| Field | Example | Note |
| --- | --- | --- |
| Location | Pallet Town | Map group and number mapped to a name |
| Position and facing | x=6, y=8, facing up |  |
| Game mode | overworld, battle, or dialog/menu | Selects which hints the prompt includes |
| Party | Charmander Lv 7, HP 18/23, moves and PP | One line per Pokémon |
| Battle | Opponent species, level, HP percent | Only while in battle |
| Badges and money | 0 badges, 3000 |  |
| Progress flags | Has Pokédex, starter chosen | Also feed milestone detection |

Not in version 1:

- **Tile grid** (walkable, wall, door, grass, NPC around the player). It is the most work to extract and the biggest help with navigation, so it is the first later addition.
- **Dialog text from RAM.** The screenshot already carries it.

**Where addresses come from.** Take every address and struct offset from the pret decompilation projects (pokefirered, pokeemerald, pokeruby) and their symbol files. Do not copy them from forum posts. Two Gen 3 traps:

- FireRed, LeafGreen and Emerald move the save blocks around in RAM during play. Read through the save-block pointers every turn and never cache an absolute address.
- Party data is partly encrypted. Level, HP and status sit in the plain part of each party entry. Species and moves sit in sub-blocks that are encrypted and shuffled per Pokémon, so the reader must decode them.

## Actions and turn loop

One model call returns a short sequence of button presses, and the harness stops the sequence early when something changes. This keeps walking cheap and menus careful without two modes.

**Reply format.** The model must return exactly this shape, enforced by a JSON schema where the runtime supports it:

```json
{
  "reasoning": "one or two sentences",
  "actions": [{"button": "UP", "count": 3}, {"button": "A"}],
  "note": "optional text to save to notes"
}
```

- Buttons: A, B, UP, DOWN, LEFT, RIGHT, START, SELECT.
- At most 12 presses per turn in total.
- `reasoning` comes first so the model thinks before it commits to actions.

**Turn loop:**

1. Read facts from RAM and take a screenshot.
2. Compare with the state before the last action and write the feedback line.
3. Check milestones and the stuck detector.
4. Build the prompt and call the model.
5. Validate the reply. On an invalid reply, retry once, then skip the turn and log it.
6. Execute presses one at a time. After each, wait for the game to settle and check the stop events.
7. Log the turn.

**Stop events.** Any of these drops the remaining presses and ends the turn:

- A battle started or ended.
- A dialog or menu opened or closed.
- The map changed.
- A direction press left the position unchanged (blocked).

**Feedback line.** The harness states what happened so the model does not infer it from pixels. Examples:

- "Moved 3 of 5 steps up, then blocked at (6,4)."
- "Pressed A: a dialog opened."
- "Nothing changed after A, A, A."

## Prompt and memory

The prompt has the same six parts in the same order every turn, and only the harness can write the facts. A fixed layout matters more for small models than for large ones.

| # | Part | Written by | Size target |
| --- | --- | --- | --- |
| 1 | Rules: buttons, reply format, "your memory of this game may be wrong; trust what you observe" | Fixed text | About 300 tokens |
| 2 | Facts from RAM | Harness | About 200 tokens |
| 3 | Notes: current goal, things tried, things learned | Model | Capped at 600 tokens |
| 4 | Summary of older turns | Model, on request | About 200 tokens |
| 5 | Last 6 turns: actions and feedback, no images | Harness | About 400 tokens |
| 6 | Current screenshot and the feedback for the last action | Harness | One image |

Size targets are starting guesses to tune in the first runs.

**Notes.** The notes live in `notes.md` in the run folder.

- The model adds a note through the `note` field of its reply.
- The harness stamps each note with the turn number and location.
- When the notes pass the cap, a separate call asks the model to rewrite them shorter.

**Summary.** Every 20 turns a separate call asks the model to fold the turns leaving the window into the running summary.

**Notes review.** Every 50 turns a separate call shows the facts and the notes side by side, and asks which notes are contradicted or stale. This is the guard against a wrong belief being written once and trusted forever.

**Images.** Only the current screenshot is sent. Older frames stay on disk for the log.

## Stuck handling

The harness escalates through three levels before it asks for a human. Loops are the most common failure, so this ships in version 1.

| Level | Trigger | Response |
| --- | --- | --- |
| 1. Nudge | Same state and same actions 3 turns running | Add a line: "You have repeated this 3 times with no change. Try something different." |
| 2. Rethink | No new map and no milestone for 150 turns | Separate call: restate the goal and list three options not yet tried; result replaces the goal note |
| 3. Ask for help | No new map and no milestone for 500 turns | Save a checkpoint, flag the run, notify the operator, and keep playing unless configured to pause |

The turn counts are starting guesses.

**State fingerprint.** Level 1 compares map, position, facing and game mode. In menus and dialogs, where those do not change, it also compares a hash of the screenshot.

**Human intervention.** The operator has three options:

- Type a hint. It is added to the next prompt, labelled as coming from a human.
- Take the controls in mGBA, then resume the run.
- Load an earlier checkpoint.

Every intervention is logged with its turn number. A run with any intervention is marked assisted, and its summary reports the count.

**Checkpoints.** The harness saves a state every 100 turns and at every milestone.

## Model client

The harness speaks to any local server with an OpenAI-compatible chat endpoint that accepts images, so changing models means changing one config block. The config holds the base URL, model name, temperature, output token cap and thinking level.

**Model ladder.** Get everything working on the top rung first, then walk down.

| Rung | Model | Runtime | Purpose |
| --- | --- | --- | --- |
| Ceiling | Qwen3.8-Flash-Next (125B mixture-of-experts, about 6B active per token) | Strata | Proves the harness works; about 20 tokens/s on this machine |
| Mid | A dense vision model of 8 to 9B | llama.cpp with Vulkan, or LM Studio | Fits in 12 GB VRAM at 4-bit |
| Small | A vision model of about 4B | Same | The interesting range |
| Floor | A vision model of 2B or less | Same | Expected to fail; shows where the floor is |

Pick the specific small models when you reach that phase. The list changes month to month. Model size figures for Qwen3.8-Flash-Next are from [PC Watch's coverage of Strata](https://pc.watch.impress.co.jp/docs/news/2145142.html).

**Structured output.** The client sends the reply schema wherever the runtime supports schema-constrained output. Where it does not, the client validates the reply and retries once. Whether Strata supports it is an open question below.

**Speed budget (estimate).** At 20 tokens/s, a 120-token reply takes 6 seconds. With prompt processing and settling, expect roughly 8 to 10 seconds per turn, so 1,000 turns take about 2.5 hours. To hold that:

- Cap replies at 150 tokens.
- Set thinking to off or low.
- Keep the prompt prefix (rules, then facts) stable so the runtime can reuse its cache.

## Runs, milestones and logging

A run is a config, a starting save state and a turn budget, and it ends with a summary file that can be compared with other runs. Short scenarios from fixed starts make model comparisons take minutes, not hours.

**Scenarios for FireRed.** Budgets are guesses to tune after the first runs.

| Scenario | Starts at | Passes when | Budget (turns) |
| --- | --- | --- | --- |
| S1 Leave home | Bedroom, after the intro | Player is outdoors in Pallet Town | 100 |
| S2 Get a starter | Outdoors in Pallet Town | Party holds one Pokémon | 300 |
| S3 First battle | Oak's lab, starter just chosen | Rival battle is over | 100 |
| S4 Pokédex | Oak's lab, after the rival battle | Pokédex obtained | 1,000 |
| S5 First badge | Viridian City, with Pokédex | Boulder Badge obtained | 5,000 |
| Open run | Bedroom, after the intro | Runs until the budget ends | Set per run |

**Milestones.** Detected from RAM, never from the model's own claims: left the house, starter obtained, rival battle done, reached Viridian City, Pokédex obtained, reached Pewter City, Boulder Badge.

**Run folder.** `runs/<date>_<model>_<scenario>/` holds:

- `config.toml`: a copy of the full config, including every help switch.
- `turns.jsonl`: one record per turn.
- `frames/`: one PNG per turn.
- `notes.md`: the model's notes as they stand.
- `checkpoints/`: save states.
- `summary.json`: the result.

**Turn record.** Each line of `turns.jsonl` holds the turn number, time, facts, full prompt, raw reply, parsed actions, presses actually executed, stop event, feedback line, latency, token counts, stuck level and any intervention.

**Summary metrics.** Pass or fail, milestones reached and the turn each was reached, invalid-reply rate, stuck events per 100 turns, interventions, and seconds per turn.

## Help switches

Every form of help is a boolean in the config, and every run records which were on. This is what turns "how small can the model be" into a result per level of help.

| Switch | Default | What the model gets | Built in phase |
| --- | --- | --- | --- |
| `screenshot` | On | The game image | 3 |
| `ram_facts` | On | Location, party, badges and game mode as text | 3 |
| `action_feedback` | On | What the last action did | 3 |
| `loop_detection` | On | Nudges and rethink calls when stuck | 4 |
| `notes` | On | Its own persistent notes | 4 |
| `turn_summary` | On | A running summary of older turns | 4 |
| `grid_overlay` | Off | Coordinate labels drawn on the screenshot | 7 |
| `tile_grid` | Off | A text map of nearby tiles | 7 |
| `exploration_map` | Off | Visited areas and unexplored exits | 7 |
| `pathfinder` | Off | A "walk to (x, y)" action | 7 |

**Presets.** Three named sets cover most comparisons:

- `pixels_only`: the screenshot and nothing else.
- `baseline`: the version 1 defaults above.
- `full`: everything on.

## Build order

Eight phases, each with a test that says it is done. Phases 1 to 5 are version 1; the experiment itself starts at phase 6.

1. **Bridge.** A script loads a save state, presses a scripted sequence, saves screenshots and reads the game code. Done when it runs 1,000 presses without a dropped or doubled input.
2. **State reader for FireRed.** Done when the printed facts match the screen while you play by hand from Pallet Town through Route 1 and one wild battle.
3. **Minimal loop on the ceiling model.** Screenshot, facts and feedback, with no memory. Done when 200 turns run unattended with no crash and under 2% invalid replies.
4. **Memory and stuck handling.** Notes, summary, notes review and the three stuck levels. Done when the ceiling model passes S1 and S2.
5. **Scenarios and summary.** Done when one command runs a named scenario and writes `summary.json`.
6. **Model ladder.** Run S1 to S3 on each rung with the `baseline` and `pixels_only` presets. Done when there is a pass/fail table per rung and preset.
7. **Extra help.** Add the tile grid, exploration map and pathfinder in that order, each only if the ladder results call for it.
8. **Second ROM profile.** Add Emerald or LeafGreen. Done when S1-equivalent passes with no change to the core. This is the test of the adapter boundary.

## Open questions and risks

Six things are unverified, and two of them could change the design.

Could change the design:

- [ ] **Does Strata accept images and a JSON schema on this card?** It is reported to offer an OpenAI-compatible API with optional image input. Test both in phase 3. Without schema support the client falls back to validate-and-retry.
- [ ] **Can the ceiling model pass S1 and S2 with baseline help?** If not, build the tile grid before walking down the ladder, since smaller models will not do better.

Need a measurement or a decision:

- [ ] **Start point.** The spec assumes runs start after the intro. Starting from power-on adds the name-entry screen, a known trap, and could be its own scenario.
- [ ] **Screenshot round trip.** mGBA-http writes screenshots to disk. Measure the time per turn in phase 1.
- [ ] **Game mode from RAM.** Confirm FireRed has a reliable signal for "dialog or menu open". If not, detect it from the screenshot.
- [ ] **Small-model runtime on AMD and Windows.** Confirm llama.cpp with Vulkan runs the mid and small rungs with image input at usable speed.

Standing risks:

- **Budgets and thresholds are guesses.** Every turn count in this spec should be revisited after the first ten runs.
- **ROM revision.** Addresses differ between revisions. The harness checks the game code and checksum at start and refuses a ROM it has no profile for.
- **Version 1 may be too thin for any small model.** That is a valid result, and the switches in phase 7 exist to find out how much help closes the gap.
