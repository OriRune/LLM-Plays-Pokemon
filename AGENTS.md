# Agent guide: LLM Plays Pokémon harness

This file is for any agent working in this folder: the orchestrator and the agents it delegates to. Read it before you touch anything. If you were given a work package ID (such as `WP2.3`), find it in the table below after reading the rules.

## What we are building

A Python harness that lets a local vision model play Pokémon FireRed on an in-process mGBA core, with every form of help behind a config switch. The experiment it serves is "how small can the model be at each level of help", so the things that matter most are that runs are reproducible, that results are logged completely, and that the harness never tells the model something a switch says it should not know.

The design is in `LLM Plays Pokémon Harness Spec (v0.2).md`. That spec is the source of truth. Read the sections that cover your work package before writing code. If the spec is wrong, unclear or contradicts what you find in the emulator, say so in your report and do not quietly build something different.

## Who does what

One orchestrator (Claude Fable) owns the plan, the interfaces and integration. It delegates work packages to Opus, Sonnet and Haiku agents and reviews what comes back.

| Tier | Gets work like | Why |
| --- | --- | --- |
| Orchestrator | Interfaces, anything that crosses the core/adapter boundary, integration, phase "done" tests, spec changes, anything needing the user | It holds the whole design and the user's decisions |
| Opus | Work where the answer has to be discovered: reading game state from RAM, the emulator bridge, settling and stop events | Mistakes here are subtle and look like model failures later |
| Sonnet | Well-specified modules with a clear interface and test: model client, prompt builder, logging, config, scenario runner, tools | The contract is fixed; the job is to implement it cleanly |
| Haiku | Mechanical or read-only work: fixtures, running the suite and reporting failures, triaging `turns.jsonl`, spot-checking frames against facts, small renames | Fast and cheap; no design judgement needed |

If you are a delegated agent, do your package directly. Do not spawn further agents.

## Environment

Checked on Nov 23, 2026. Verify anything you depend on; do not assume it still holds.

- Linux, 12 cores, 125 GB RAM, Radeon RX 6700 XT (12 GB VRAM).
- Python 3.12.3 with `pip`. `uv` is not installed. Use the project virtualenv at `.venv/` (`.venv/bin/python`, `.venv/bin/pip`); never install into the system Python.
- mGBA 0.10.5 is built from the official source into `build/` and its Python bindings import from the virtualenv (`import mgba.core`). `tools/setup_mgba.md` explains the build; `tools/check_mgba.py` is a working example of the bindings' API. There is no system mGBA and no GUI build.
- Installing system packages needs `sudo`, which only the user can do: report the exact command you need and stop.
- Strata 0.2.11 is at `~/.local/bin/strata`, with models under `~/strata-models`. Ollama is serving on `127.0.0.1:11434` and is not used by this project. `llama-server` is not on PATH; the user's llama.cpp builds and models are listed in the registry `tools/serve_model.py` reads.
- The ROM is `Pokemon Fire Red.gba` in the project root: FireRed US v1.0, game code `BPRE`, revision 0, SHA-1 `41cb23d8dccc8ebd7c649cd8fbb58eeace6e2fdc`. The filename has spaces, so always quote it and take the path from config, never hard-code it.
- The folder is a git repository. Do not commit, branch or stash; the orchestrator handles git. Do not delete or overwrite files outside your package.
- pret sources are in `vendor/pret/pokefirered` (source, pinned to commit `e93eb12a`) and `vendor/pret/pokefirered-symbols` (sym files). The generated address table is `harness/gen3/profiles/firered_us_v10_symbols.py`; to add a symbol, add it to `tools/symbols_firered.txt` and re-run `tools/gen_symbols.py` (the command is in the file header of the script).

## Findings so far

Things earlier packages learned that later ones need. Each was read from the pret source; "verified" means it has also been checked in the emulator.

- **Thumb bit.** The symbol table lists functions at even addresses, but a function pointer stored in RAM (such as `gMain.callback2`) has bit 0 set. Compare against `address | 1`.
- **The start menu is a task, not a main callback.** `gMain.callback2` stays `CB2_Overworld` while it is open. Look for `Task_StartMenuHandleInput` in `gTasks`. Battle transitions are likewise a task (`Task_BattleTransition`).
- **Text printers are static.** There is no `gTextPrinters`; the array is `sTextPrinters`, 32 entries, each with an `active` byte.
- **Field control lock** is `sLockFieldControls`, the flag `ArePlayerFieldControlsLocked()` returns. Script state is `sGlobalScriptContextStatus`.
- **`gMain` has an `inBattle` bit** at offset 0x439, bit 1.
- **Struct definitions:** `SaveBlock1` and `SaveBlock2` in `include/global.h`; `Pokemon`, `BoxPokemon`, `BattlePokemon` in `include/pokemon.h`; `Main` in `include/main.h`; `ObjectEvent`, `PlayerAvatar`, `MapHeader` in `include/global.fieldmap.h`; `TextPrinter` in `include/text.h`; `Task` in `include/task.h`. The character map is `charmap.txt` at the repo root.
- **Emulator (verified):** about 1,740 frames per second; a default press costs 15 ms; `read_range` of 4 KB costs about 1 µs. The same script gives byte-identical frames, RAM and state in fresh processes.
- **Use `MgbaBridge` (`harness/emu/bridge.py`) for everything.** Do not use the raw bindings: `core.memory.u8[...]` reads through the CPU bus (slow, and with side effects on I/O registers), the ROM buffer moves about 12 frames after power-on so cached pointers crash, and temporary `VFile` wrappers crash when garbage-collected.
- **Input timing (verified in the bedroom and menus).** Keys set before `step()` are seen in that step's first frame. The game skips reading keys on busy frames: 2 to 4 frames per start-menu cursor move, up to 12 on scene changes. Holding the direction the player faces for 1 to 16 frames walks one tile, 17 or more walks two. Holding a new direction for 1 to 8 frames only turns; 9 to 24 turns and walks one tile. Press timing is 12 frames held and 12 released, kept in the FireRed profile as `PRESS_HOLD_FRAMES` and `PRESS_RELEASE_FRAMES`. Battle lag has not been measured.
- **After a press the player can still be mid-step.** A turn-and-step finishes about one frame after a 24-frame press. Always settle before reading position.
- **States are mGBA's PNG format,** 15 to 40 KB, holding a screenshot, the raw state and the flash contents; opening one as an image shows its screenshot. After a load, a few audio bookkeeping bytes in the state differ from a run that never loaded; frames and RAM do not. No BIOS file is used.
- **Text (verified against ROM and RAM).** Decode with `harness.gen3.text.decode` / `decode_pages`. A message buffer holds several boxes of text: `FB` clears the box and starts a new page, `FA` scrolls one line, `FE` is a new line. Raw battle string templates need `battle=True`; the expanded buffers (`gStringVar4`, `gDisplayedStringBattle`) do not.
- **Text buffers go stale.** In the bedroom, with nothing on screen, `gStringVar4` still holds the last line of the intro. A buffer's contents say nothing about whether text is showing; that has to come from the message box and text printer state.
- **Profile (verified against the ROM).** `from harness.gen3.profiles import profile_for`; `profile_for(bridge)` returns the FireRed profile or refuses the ROM. It gives `symbol(name)`, `species_name`, `move_name`, `item_name`, `ability_name`, `type_name`, `nature_name`, `map_name(group, num)`, `map_constant`, `flag_id(name)`, `var_id(name)`, `status_conditions`, the 24 substructure orders, and `press_hold_frames` / `press_release_frames`. Every species, move, item, ability, type and nature name matches the ROM entry by entry; flags and vars rest on the pret headers alone.
- **Save-block reader (verified on the trainer card, bag, option menu and Pokédex screens).** `harness/gen3/reader.py`: `Reader(bridge, profile)` with `snapshot()`, `story()`, `progress_signature()` and single accessors (`map_id`, `position`, `facing`, `flag`, `var`, `badges`, `money`, `bag`, `last_battle_outcome`, ...). A snapshot costs about 55 µs.
- **Story progress (verified by watching each change in the emulator).** `FLAG_SYS_POKEMON_GET` (0x828) is set on the frame the starter joins the party. The lab scene var `VAR_MAP_SCENE_PALLET_TOWN_PROFESSOR_OAKS_LAB` (0x4055) is 2 at the yes/no box, 3 after the rival takes his Pokémon, 4 after the rival leaves following the battle, 5 after the Viridian Mart clerk's parcel message, 6 at the end of Oak's Pokédex scene. "Parcel obtained" is the mart scene var (0x4057) at 1 or more, set on the frame the parcel (item 349) enters the bag. `FLAG_SYS_POKEDEX_GET` is 0x829; badges are 0x820..0x827. Maps: Pallet Town 3.0, Viridian City 3.1, Route 1 3.19, Oak's Lab 4.3, bedroom 4.1.
- **The first rival battle cannot be failed.** Lab var 4 and `FLAG_BEAT_RIVAL_IN_OAKS_LAB` are set after a win or a loss, and the party is healed either way. A win gives +80 money and experience; `gBattleOutcome` (1 won, 2 lost) holds until the next battle starts and is exposed as `last_battle_outcome`. Wild battles never change money.
- **The encryption key is renewed whenever the save blocks move** (after battles and on some warps), so raw money and bag quantities change without anything happening. Always decode before comparing.
- **Control is briefly, falsely free.** A wild encounter starts one frame after the step ends, and an on-entry map scene locks the field a few frames after a door fade-in ends. A press in that gap only turns the player. Settling needs several consecutive idle frames, not one.
- **Characters are in `gObjectEvents` only when near the screen.**
- **More states.** `tests/fixtures/reader/` holds 8 states rebuilt by `build_reader_states.py` (about 22 s), including `viridian_pokedex` (Viridian City south entrance with the Pokédex, Charmander Lv 8 at 15/26: the S5 candidate), `rival_lost`, and `viridian_mart_shopping`. Its builder finds paths over the live map grid and fights battles on the way. Adding a state to `states/firered/` requires extending `EXPECTED` in `tests/test_reader.py` and running the builder with `--dumps-only`.
- **S5 start state (verified by readers and by eye).** `states/firered/s5_viridian_pokedex.state`: Viridian City, one tile south of the Pokémon Center door, Charmander Lv 8 healed to 26/26 with full PP, Potion x1, Poké Ball x5, money 3080, Pokédex obtained. Rebuilt by `tools/build_state_s5.py` (about 1.3 s from the candidate, 17 s with the full chain). `states/firered/` now holds 19 states. Every address in `party.py` and `reader.py` now comes from the generated symbol table.
- **Save states (verified by eye and by test).** `states/firered/` holds 18 states built from power-on by `tools/build_states.py` (752 presses, about 15 s); `states/firered/README.md` lists each with map, position and party. Player RED, rival BLUE, Charmander, text FAST, battle scene OFF. Scenario starts are `s1_bedroom`, `s2_pallet_outdoors`, `s3_lab_starter_chosen`, `s4_lab_after_rival`; the `fx_*` states cover dialog printing and open, yes/no, start, party and bag menus, mid-step, a door transition, a cutscene, and rival and wild battles at the action menu, move menu and a message.
- **Game behaviour learned while scripting (verified in the emulator):**
  - `SaveBlock1.pos` jumps to the destination tile when a step starts. `gPlayerAvatar` +2 (`runningState`) and +3 (`tileTransitionState`) show whether the player is still moving.
  - "Text printer active" does not mean "still printing". Battle text waiting for A keeps printer 0 active in state 2. Field and sign text: the printer goes inactive when done and the script waits with `sGlobalScriptContext.mode == 2` and `nativePtr == WaitForAorBPress`. FAST text prints about one character per frame.
  - The picture is one frame behind RAM: a battle controller switches to the action or move menu one frame before the menu is drawn.
  - The first rival battle uses Oak's tutorial battle controller. `HandleInputChooseAction` is a static function in four controllers (player 0x0802E438, Safari 0x080DD5A4, Oak/old man 0x080E763C, Pokédude 0x08156140). `gBattlerControllerFuncs[0]` keeps a stale pointer after a battle ends.
  - pret has two option-menu names swapped: while the option menu runs, callback2 is `CB2_InitOptionMenu`.
  - Leaving a house: callback2 is `CB2_LoadMap2` for about 9 frames, then a fade-in of about 42 frames (`gPaletteFade.active`, bit 15 of the u16 at +6) with field controls locked; control returns about 96 frames after the press.
  - Only one tile of each doormat warps, and the player must press toward the edge again from the mat. Signs open when walked into, with no A press. The start menu ignores keys on its first frame and remembers its cursor index.
  - The game heals the party after the first rival battle.
- **Party and battle data (verified on the summary screen and across 400 wild encounters covering all 24 substructure orders).** `harness/gen3/party.py`: `read_party`, `read_battlers`, `party_experience_total`, `party_line`, `opponent_line`, `battler_line`.
  - In battle, HP, PP, status and stat stages are live in `gBattleMons`, and the party copy changes in the same frame. Experience is live only in the party copy; the battle copy's experience never updates.
  - Battle structures are stale outside battle, not zeroed: after the rival battle they still show the pre-heal Charmander. Show `read_battlers` output only when the mode says a battle is running. `gEnemyPartyCount` is not maintained and reads 0 mid-battle.
  - A party slot can be caught mid-update at a frame boundary: the game decrypts it in RAM to edit it. The decoder handles the decrypted case; a `bad_checksum` slot should be re-read after one frame before it is reported.
  - ROM table strides differ from the pret struct sizes: `gSpeciesInfo` is 28 bytes per entry and `gBattleMoves` 12.
  - **Mode, idle and on-screen text (verified: 18 states, 11 traced sequences, 846 idle frames each probed with a press).** `harness/gen3/mode.py`: `read_mode(bridge, profile) -> ModeState(mode, detail, idle, waiting_for, text, text_printing, debug)`. About 50 µs per call.
  - Modes are `battle`, `overworld`, `other`. A step in progress is `overworld` with detail `walking` and not idle, so the mode does not flip during a step. Details include `free`, `dialog`, `yes_no`, `start_menu`, `party_menu`, `bag`, `option_menu`, `cutscene`, `transition`, `battle_action_menu`, `battle_move_menu`, `battle_message`, `battle_busy`, `battle_transition`, `unknown`.
  - **Settling policy:** step one frame at a time until `idle` holds for 2 consecutive frames, with a cap of 1800 frames. Longest waits seen: 723 frames for the Oak escort, 420 for a save, about 400 for a battle turn, 289 from a grass step to the wild-battle message.
  - **Still not read (the quiet rule or the cap applies):** the PC storage menu and boxes, the town map, the double-battle target choice, and anything `unknown`. The Mart, Pokémon Center choice box, bag, naming screen, Pokédex, level-up box and the battle prompts (next Pokémon, learn a move, nickname after a catch, item use) are read properly since WP2.4b.
  - **`text`** covers field dialogs and signs (current box only), yes/no and multichoice questions with their options, save messages, battle messages and prompts, the battle action and move menus, the start, option, party and bag menus and their submenus, the Mart list with prices, quantity boxes, the naming screen (name so far and cursor), the summary pages, the level-up box and Pokédex lists, with `> ` before the entry under the cursor. Battle messages that advance by themselves are visible only while printing; `act()` collects them into `seen_text`.
  - **Menus in their on-screen layout (WP2.11, verified against frames at every cursor position).** Menus laid out as a grid on screen are shown as one, built by `mode.grid`: the battle action and move menus (two rows of two; the move menu adds `PP x/y` and `TYPE/<type>`, `-` for an empty slot, and `Switch which?` while reordering), the party menu (first Pokémon left, the others and CANCEL right) and the naming keyboard with its buttons. Every line still starts with `> ` or two spaces. `actions.cursor_label` reads a cursor in any column. The bag text is `Bag pocket: < NAME >` with the arrows the screen shows and no quantities in KEY ITEMS; the feedback says "the pocket changed to X, cursor on Y". Until Nov 29, 2026 the 2×2 menus were listed as a column, and in a real run the model pressed DOWN for BAG on ten turns in a row. The core prompt keeps the first line's indent (`prompt._trim_block`), and the viewer counts menu cells, not lines. Safari labels come from pret only. Not in any text: the start-menu help line, item descriptions, the Mart's money box, Pokédex seen/owned counts.
  - **Lag frames:** `gMain.intrCheck & 1` still set at a frame's end means RAM is half-written and keys are not read. Saving takes about 275 such frames.
  - **Not modelled:** trainers spotting the player (no state has one), double battles, Safari Zone, evolution.
  - Symbol aliases for duplicated names: `Alias = Name@0xADDRESS` in `tools/symbols_firered.txt`.
- **Facts, milestones, scenarios, fingerprint (verified on all 27 states and on driven transitions).**
  - `harness/gen3/facts.py`: `read_facts(bridge, profile) -> Facts` (`text`, `dialog_text`, `data`, `mode`, `location`, `progress`, `mode_state`, `milestones_now`, `retry_advised`); `fingerprint(facts, frame)`; `play_panel(bridge)` for the manual-play window. About 0.2 to 0.4 ms per read; the block is 40 to 85 tokens in early game.
  - `retry_advised` is true on lag frames (about 1.8% of frames) and when a party slot is torn; `progress` and `milestones_now` are empty then. Re-read a frame later.
  - Battle lines appear only while the mode is battle and the battler data matches the party, so stale battle data never shows.
  - `harness/gen3/milestones.py`: `MilestoneTracker`. Call `reset(facts.milestones_now)` right after loading a state, then `update(facts.milestones_now)` after each act. Names: `left_house`, `starter_obtained`, `rival_battle_done`, `reached_viridian_city`, `parcel_obtained`, `pokedex_obtained`, `reached_pewter_city`, `boulder_badge`. `left_house` fires on the frame the map becomes Pallet Town, while the door fade is still running.
  - `harness/gen3/scenarios.py`: `scenario_table()`, `find_scenario("S1")`. Names `s1_leave_home`, `s2_get_starter`, `s3_first_battle`, `s4_pokedex`, `s5_first_badge`, `open_run`.
  - The fingerprint uses map, tile, facing and mode detail; a digest of on-screen text; battler HP and PP in battle; and a coarse picture digest only for screens with no text (bag, summary, trainer card). The party submenu and Pokédex are not fully stable under it.
- **Press execution and adapter (verified by scripted play of S1 to S3 through `act()` only, and about 12,700 random presses with no invariant failure).** `harness/gen3/actions.py`, `harness/gen3/adapter.py` (`Gen3Adapter(bridge)`).
  - **Stop events** are `map_changed`, `mode_changed`, `blocked` and `dialog_changed`; the policy table is in the `actions.py` docstring. In short: cursor moves, dialog pages, battle messages, FIGHT then a move, and backing out with B all continue; a new question, a menu or screen appearing after text, and any change of coarse mode stop. Opening a dialog with A stops (it is a mode change), and so does crossing a map edge.
  - **Settling:** 2 idle frames, cap 1800. Screens that never report idle use a quiet rule: no lag, fade or printing, and an unchanged control signature (callbacks, tasks, printers, script state, menu state) for 30 frames. A press costs about 30 ms in the overworld, 0.6 s for a battle turn, 2.2 s when capped.
  - **Known gaps after WP2.4b:** the PC's own menu is idle but has no text, and its storage screens rely on the quiet rule; Pokédex lists show no numbers and the habitat page has no text; typing on the naming screen and changing a quantity give the feedback "the screen changed" without saying the new value. Three hunt seeds (about 12,000 presses) now meet no cap, no unknown screen and no quiet settle.
  - `ActResult.details` carries per-press diagnostics (how each settle ended, cap hits, policy rows) into the turn log as `extra.act_details`.
- **More reader facts (WP2.4b, verified against frames).** New details: `forget_move`, `naming_screen`, `shop_list`, `quantity`, `pokedex`, `multichoice`, `bag_submenu`, `party_submenu`, `summary`, `save_dialog`. Menu screens reuse `gStringVar4`, so its text is trusted only when a printer's `currentChar` sits just past its first terminator; instant (speed 0) prints go through `sTempTextPrinter` and are rebuilt from the ROM template. `PokemonSummaryScreenData.moveIds` is at 0x3258, not the 0x325A the pret comment gives. The whiteout message prints in window 1 and waits for A or B. Catch results depend on exact press timing, so any change to which frames count as idle changes scripted outcomes: rebuild and re-capture `tests/fixtures/mode/` together. A model can save the game from the start menu; the save goes to in-memory flash and does not touch the state files.
- **With no save file the main menu goes straight to the new-game intro.** `boot_to_bedroom` in `tests/test_bridge.py` scripts power-on to the bedroom in 182 presses.

## Layout

```
harness/
  core/          generic; knows nothing about Pokémon
    interfaces.py    Adapter and Bridge protocols, shared dataclasses
    config.py        config schema, help switches, presets
    reply.py         reply schema and validation
    model_client.py  OpenAI-compatible chat client
    prompt.py        prompt assembly
    memory.py        notes and turn history
    stuck.py         fingerprint recurrence, progress, escalation
    loop.py          the turn loop
    runlog.py        run and trial folders, turns.jsonl
    runner.py        scenarios, trials, summary.json
    saves.py         named saves, finding a checkpoint to resume from
    story.py         the story of a run: digests of stretches of play, the model-written entries
    operator.py      the operator's command queue (pause, presses, goals, hints, commands)
  emu/
    bridge.py        libmgba Bridge
  gen3/          knows nothing about models
    adapter.py       implements the Adapter protocol
    profiles/        one module per ROM: addresses, map names, states
    reader.py        save-block pointers, struct reads
    party.py         party decode, including encrypted sub-blocks
    team.py          party and opposing side as generic team members for the watch window
    icons.py         party-menu icons read from the ROM at run time
    explore.py       exploration memory, novelty tokens
    pathfind.py      finding a way over the current map for the walk_to action
    cheats.py        the operator's testing commands (give, take, money, flag, var, heal)
    tilemap.py       text map of the screen
    text.py          Gen 3 character map and text decode
    mode.py          game mode and idle detection
    facts.py         facts block
    actions.py       press execution, stop events, feedback line
    milestones.py    milestone detection
tools/           scripts run by hand: play.py, state builders, symbol extraction
states/firered/  scenario save states
tests/           unit tests, plus fixtures/ with captured RAM dumps
vendor/pret/     decompilation sources, reference only
runs/            run output; never edit by hand
```

## Rules that hold everywhere

Each rule is here because breaking it produces a bug that is hard to see.

1. **Keep the boundary.** `harness/core` must not import from `harness/gen3` or `harness/emu`, and `harness/gen3` must not import the model client or prompt code. The whole point of the adapter is that a second game is a new adapter and not a rewrite. A test enforces this.
2. **Addresses come from pret, with the symbol name.** Every address and struct offset comes from the pret decompilation (`pokefirered` for this ROM) and its symbol file, and each entry in a profile carries the symbol name as a comment. Do not take addresses from forum posts, wikis or memory: they are often for a different revision and fail silently.
3. **Never cache a save-block address.** FireRed moves the save blocks in RAM during play. Read through the save-block pointers on every read.
4. **`vendor/` is reference only.** Read it. Do not build it, run anything from it, or import from it.
5. **The emulator only advances when the bridge steps it.** No wall-clock sleeps, no real-time waits, no threads stepping the core. Determinism depends on this, and determinism is what makes a trial replayable.
6. **Switches control what the model sees, nothing else.** The harness always reads RAM for stop events, settling, milestones and logs. Check a switch only at the point where content is added to the prompt. The one exception is help that acts for the model (`auto_advance_text`, later the pathfinder): the loop passes that switch to `Adapter.act`.
7. **Milestones and pass/fail come from RAM, never from the model's reply.**
8. **No game knowledge in prompts beyond what the spec lists.** No walkthrough text, no hints about where to go. Button meanings and the reply format are fine.
9. **No calls to cloud model APIs from the harness.** The models under test are local. The client talks to a configurable base URL and nothing else.
10. **Never modify, move or rename the ROM, and never copy it into `runs/` or fixtures.**
11. **Log, don't summarise.** A turn record keeps the full prompt and the raw reply. If something was truncated, retried or skipped, the record says so.

## Tests

- Run with `.venv/bin/python -m pytest -q`.
- Tests that need the ROM or the emulator are marked `rom` and skip themselves when either is missing. Everything else must pass without them.
- Decoders (party, text, mode) are tested against RAM dumps captured from real save states and stored in `tests/fixtures/`, so they can be checked without the emulator. A decoder with no fixture from the real game is not tested.
- Code that reads RAM is not done until its output has been compared with what is on screen in the emulator. Reading the decompilation and reasoning that it must be right does not count.

## How to work a package

Your brief names a package ID, the files you own and the done test.

- Edit only the files your package owns. If you need a change elsewhere, most often in `harness/core/interfaces.py`, describe the change in your report and let the orchestrator make it. Other agents may be working in neighbouring files at the same time.
- Do not edit this file or the spec.
- Do not add dependencies beyond what your brief lists without saying so in your report.
- Keep modules small and plain. No frameworks, no plugin systems, no abstractions for games we do not support yet.

**Report back** in this shape, and keep it short:

1. What you built, by file.
2. What you ran and what it printed: the exact command and the pass/fail counts or key output.
3. What you could not verify, and why.
4. Anything that surprised you, especially where the game or the emulator did not behave as the spec assumes.
5. Changes you need from the orchestrator.

Report failures plainly. "The done test fails on the start menu case" is useful; "mostly working" is not. If you are blocked, by a missing system package or a spec gap, stop and say what you need.

## Work packages

Status is kept by the orchestrator. Packages in the same phase can run in parallel unless one depends on another.

Done: WP0.1, WP0.2, WP1.1, WP1.3 (table spot-checked in the emulator: `gMain.callback2` resolves to named callbacks and the save-block pointers move during boot), WP1.2, WP3.3, WP3.5, WP3.6, WP3.7, WP4.1, WP2.1, WP2.2, WP2.3, WP2.4, WP2.5, WP2.6, WP2.8, WP2.7 (headless checks only; not yet tried by a person), WP2.4b, WP3.4, WP4.2, WP5.1, WP5.2, WP3.8 and WP4.3 (the whole stack has run end to end on the real game with a scripted stand-in model: two S1 trials passed and both replayed identically; nothing has run with a real model yet), WP3.2 (probed against the real model: text, image and JSON replies work, thinking is off with `reasoning_effort: "none"`), WP2.9 (hand play by the user: idle, mode, dialog, position, party, money and milestones all matched the screen), WP4.6, WP7.1, WP7.2, WP7.3, WP7.4, WP7.5, WP8.1, WP8.2, WP8.3, WP8.4, WP8.5, WP8.6, WP8.7, WP2.10, WP4.7, WP7.6, WP7.7, WP8.8, WP8.9, WP8.10, WP8.11, WP8.12, WP8.13, WP2.11, WP6.1. WP3.8's 200-turn test passed on the real model.

Prompt and memory conventions (WP3.6, WP4.1): build with `build_prompt(...)` from `harness/core/prompt.py`; create notes with `Notes.from_config(config, trial.notes_path)`; add history with `HistoryEntry.from_act`; pass `observation.location` to `notes.add` unconditionally (the builder hides it when `ram_facts` is off). Notes persist across a checkpoint reload; history does not. Snapshots regenerate with `UPDATE_SNAPSHOTS=1`.

Turn history (WP4.6; real battle checked in the emulator, not yet run with a real model): the prompt lists the last `prompt.history_length` turns (default 10). Under `dialog_text` each line also carries the text that went by in that turn, cut at `prompt.history_text_tokens` (80), and a text equal to an earlier listed turn's becomes "the same as turn N". `Observation.episode` is an opaque label an adapter sets while something should be remembered whole (the Gen 3 adapter: "battle N" while the mode is battle); while it is set the list reaches back over the turns that carried it, up to `prompt.episode_history_length` (20), with a line saying how many earlier turns are not shown. Build history with `History.from_config(config)` and `HistoryEntry.from_act(..., episode=observation.episode)`; read it for the prompt with `history.shown(observation.episode)`. The reflection transcript cuts each turn's text the same way.

Run log conventions (WP3.7): call `TrialLog.log_turn(record, frame)` once per turn, skipped turns included, passing the native frame; call `finalize(end_reason)` once. In a turn record, `attempts` holds only earlier rejected calls, the top-level reply fields describe the final call, and latency and token counts are totals over all calls in the turn. Key lists are `TURN_KEYS` and `TRIAL_KEYS` in `harness/core/runlog.py`.

Manual play: `.venv/bin/python tools/play.py --state states/firered/<name>.state`. Its side panel takes a facts provider with `--facts module:function` (a callable taking the bridge and returning text lines, which must never step the emulator). WP2.6 should provide one.

Model client (WP3.2): `ModelClient(config.model).complete(messages, seed=..., schema=...)` returns a `ModelResponse` or raises `ModelError`. Strata facts, read from its server source and its mock engine: thinking is on at the highest level unless the request says otherwise, so the client always sends it; thinking comes back in `reasoning_content`; a `response_format` JSON schema is accepted but decoding is not constrained, and an invalid or truncated schema reply returns HTTP 502 with the model's text lost, so `json_schema` stays off for Strata. `tools/probe_model.py <config>` checks text, image and schema requests against a running server.

Auto-advancing text (WP7.1, verified in the emulator through the adapter): `Adapter.act(presses, auto_advance_text=True)` pages through plain text after the model's presses and stops at a question, a menu, a screen it cannot read, or when the player is free; it never presses A while the player is free. Paged text is in `seen_text`, the count in `details["auto_advance"]`, and `executed` covers only the model's presses. Cap 80 presses per act (Oak's Pokédex scene needs 32). Known gap: "It won't have any effect." on the party menu has no decoded text, so paging stops there.

Text map (WP7.2, verified: 2,997 of 2,998 trial steps over 9 maps matched the game; the one miss was a person walking away): `harness/gen3/tilemap.py`, `read_tilemap`, `render`, `predict_step`; the adapter fills `Observation.map_text`, shown under the `tile_grid` switch. 15 columns by 11 rows around the player, about 0.3 ms, up to about 250 tokens. Untested because unreachable early: surfing, bikes, boulders, currents.

Exploration memory and area notice (WP7.4, verified against frames in Pallet Town, its houses, Oak's lab, Route 1 and Viridian City; not yet run with a real model): `harness/gen3/explore.py` `Explorer`; the adapter fills `Observation.explored_text` (None in battle) and `Observation.novelty`. The text is shown under `exploration_map`, now in `full` and `text_only`. The memory is reset by `start`, saved in each checkpoint's `.adapter.json` (`exploration`) and kept across a checkpoint load. Map size comes from `MapLayout` (`VMap.Xsize` is width + 15). The `area` event under `loop_detection` is counted in `summary.json` as `stuck.area_notices`; its rule is now the one under WP4.7 below. Untested: side stairs, ladders, caves.

Area notice, second version, and side goals (WP4.7; the rule was replayed over three real logs, nothing run with a real model yet): the `area` event fires when fewer than `stuck.area_min_new` (2) of the last `stuck.area_turns` (12) non-skipped turns brought a never-seen novelty token, and again every 12 turns while that holds. `seen:` tokens (blocks merely glimpsed) are no longer novelty. Detector state is version 3; versions 1 and 2 still load. `Observation.untried_text` (from `Explorer.untried_text`) names exits not used, people not talked to and sides not seen in the current place; the loop passes it to `build_prompt(untried=...)` on a turn the notice fires, and it is shown only with both `loop_detection` and `exploration_map` on. With `reflection` and `loop_detection` on, the firing also triggers a reflection. A trial resumed with its memory keeps the detector's seen tokens (`StuckDetector.inherit_seen`), with counters at zero. Switch `side_goals` (opt-in, in no preset, needs `knowledge_base`): reply field `side_goals`, `KnowledgeBase.side_goals` (in `knowledge.json` only when not empty), a prompt section after the goals, shown in the window's goals box.

Pathfinder (WP7.6; verified in the emulator on doors, stairs, mats, a counter, ledges, a person who moves, grass and a 3,011-walk soak with no failure; not yet run with a real model): switch `pathfinder`, opt-in, in no preset, refused unless `ram_facts` or `tile_grid` is on. Reply item `{"walk_to": [x, y]}` parsed in `reply.py` only with the switch on; `WalkTo` / `Action` in `interfaces.py`; `harness/gen3/pathfind.py` plans over (x, y, level) on the whole current map (`read_terrain`, `read_bodies`, `plan`; at most 64 steps and 4 replans) and `Executor._walk` in `actions.py` presses it step by step under the normal stop events, with the new stop event `walk_failed`. The tile rules now live in `tilemap.FieldGrid`. In the log a walk is `{"walk_to": [x, y]}` in both `actions` and `executed`, listed once; the route is only in `extra.act_details.walks`. Words for actions come from `reply.actions_text`. A way the planner finds can still be closed by a script: walking north past the old man in Viridian City before the Pokédex stops at "I absolutely forbid you from going through here!" and the walk reports the dialog. The old man's catching demonstration in Viridian City outlasts the 1800-frame settle cap (seen in the soak, nothing to do with walking). Untested because unreachable early: surfing, bikes, boulders, caves, ladders, side stairs.

What blocked a move (WP7.7; ledge, person, sign, wall, water, counter and map edge checked in the emulator, door and other-level cases on a fake grid only): `tilemap.blocked_note` names what is on the tile a blocked move tried to enter, from the same classification as the text map; the executor fills `ActResult.blocked_note` for the last blocked move of an act (also for a walk that ends blocked), None when it cannot tell (a script pushed the player back, someone moved). The loop appends it to the feedback and the history entry only with both `action_feedback` and `tile_grid` on, and logs it in `extra["blocked_note"]` always; `record.feedback` stays the adapter's own line.

The story of a run (WP8.9; tested on the fake game and, digests only, on three real logs; no real model has written an entry yet): `[story]` config (`enabled` false, `interval_turns` 50, `max_tokens` 300, `digest_tokens` 3000, `recent_entries` 3) or `run --story`. `harness/core/story.py` works only from generic record fields: `StoryTracker` closes a stretch every `interval_turns` turns and at a milestone, `build_digest` folds runs of plain turns into one line and keeps the turns where something happened, `write_entry` asks the model for one to four sentences (one retry, never raises). The loop calls it between turns (`_story_step`) with its own seed (`call_seed(seed, last_turn, 200 + attempt)`), so no play seed changes; the story is never shown to the model, and a test checks that a trial plays identically with it on and off. Entries go to `trial_N/story.md` and `story.jsonl` (with the full prompt and reply), and each checkpoint gets a `.story.json` sidecar that a resume with memory carries on. Observer events `story_call`, `story`, `story_failed`. Every turn record now goes through the loop's `_log` helper. CLI: `python -m harness story RUN_OR_TRIAL_DIR [--digest-only [--prompts]] [--rebuild CONFIG [--out DIR | --write]]`, following `resumed_from` back through earlier runs. Key S opens the story view in the window and the viewer.

Goals set aside (WP8.10; fake game and scripted models only): under `knowledge_base`, a goal that the model's own write (a turn's or a reflection's) leaves out of the goals moves to `KnowledgeBase.set_aside` (at most 5, with the turn, oldest dropped; in `knowledge.json` only when not empty), and a goal written again comes off it. The prompt shows "Goals you set aside" after the goals and side goals when the list is not empty. Only a reflection reply may carry `set_aside` (replaces the list, parsed leniently) to take off finished goals. An operator's goals replacement does not set the old goals aside (`park_old=False`); operator kind `set_aside` edits the list. Change kind `set_aside` in the logs.

Pinned goals and the set-aside list, second version (WP8.12; fake game and scripted models, and a replay of the Nov 28 to 29 logs): operator kind `pinned` replaces a list only the operator sets (at most 5, no text clears it, marks the trial assisted); `KnowledgeBase.pinned` is in `knowledge.json` only when not empty and is carried by checkpoints and resumes; the prompt shows it before "Your goals" as "Goals set by the person running this game"; no reply can change it, a model goal or side goal with the same words is left out, and a pinned goal is never set aside. Window key P; CLI `python -m harness operator DIR pinned "..."`. The set-aside cap is 8 (`MAX_SET_ASIDE`); a trailing "(set aside on turn N)" is stripped wherever a reply is applied and on load; `memory.is_rewording` (word overlap 0.7 over the shorter text, `REWORDING_THRESHOLD`) decides that an old goal a new goal rewords is not set aside, that a newly set-aside goal replaces the entry it rewords, and that an entry a new goal rewords is taken up again. `REFLECTION_SCHEMA` now lists `side_goals` and `set_aside`. Replayed over the real log the set-aside list still loses the user's catch goal (the model's own reflection rewrote the list without it at turn 717), so only a pinned goal is safe. To add another editable list, also add its key in `window.py`.

Memory that holds lessons (WP8.13; fake game and scripted models only): a `remember` item may carry `basis` (saw, told, guess; any other value means none, never invalid), stored on the entry; entries with basis guess are shown under "Things you guessed, not yet checked" and the reflection asks which were confirmed. A rewrite without a basis clears an earlier one. A write (entry or place note) whose words and numbers mostly occur in that turn's facts is refused (`prompt.knowledge_restate_share`, 0.5, only under `ram_facts`; `memory.restate_share`), logged as kind `refused`, reason `restates`, with `share`, and the model is told on its next turn's feedback line. At 0.5 it refuses 52 of 59 status copies in the Nov 28 to 29 logs and no lesson worth keeping, but it misses "currently at x, y" rewrites inside longer entries. Opt-in switch `place_notes` (needs `knowledge_base` and `ram_facts`): reply field `place_note` adds to the list of the current place (`Observation.location`); a rewording (`memory.is_note_rewording`) replaces, past `prompt.place_notes_max` (10) the oldest is dropped; shown numbered as "Your notes on this place"; reflections may send `drop_place_notes`. Stored under `places` in `knowledge.json`, so checkpoints and resumes carry them. Change kinds `place_added`, `place_replaced`, `place_dropped`. The reflection asks what will still be true 100 turns from now. On in `configs/kb_full_explore_strata.toml`. Not done: the watch window and the viewer have no place-notes panel (the change lines are shown).

Reply rescue (orchestrator, Nov 29, 2026): `prompt.reply_rescue` (default true). `parse_reply(..., rescue=True)` and `parse_reflection` take exactly one complete JSON object with a `reasoning` field out of a text that is not JSON alone (`reply.objects_in`), check it by the normal rules and set `rescued`; the loop logs `extra["reply_rescued"]` (a reflection: `rescued` in its record). Replayed over the overnight log it recovers 50 of 77 `not_json` replies. Thinking is off for the ceiling model, so on hard turns it reasons in the reply before the JSON.

Outage wait: `model.outage_wait_s` (default 0: off). Above 0, a play call the server failed (connection, timeout, HTTP 5xx, a broken stream) is tried again with the same seed after 10, 20, 40, then 60 s waits until it answers or that much time has passed; each failed try is in `extra.model_calls` with `retry_after_s`. HTTP 4xx and config errors are not waited on. Reflection and story calls are not retried this way. Learned Nov 29, 2026: the Strata engine holds about 80 GB of RAM, and `earlyoom` ends it (exit code -15) when other work on the machine pushes available memory under 10%; a restart takes one to three minutes, longer than the 120 s request timeout.

Dialogue a viewer can read (WP8.8; real game with a scripted model and the real window process off-screen; not yet seen by a person): `Executor.on_text_box` (set through `Gen3Adapter.on_text_box`, None when nobody watches) is called once per text box with `text`, `mode`, `new`, `advance`, `auto`, `button`: before A or B goes out on a finished box, after a box that went by on its own, and for the message an act ends on. The loop forwards it as the observer event `text_box` (with turn and `by`: model, auto or operator). With `--watch`, `WatchedBridge.text_box` holds the picture before an advancing press for `--watch-read-speed` characters a second (default 25, 0.8 to 4 s a box, shorter above x2, none at max, never for the operator's presses), sleeping only; a test shows the game state is identical with and without. The window has a DIALOGUE panel under the party row and a "text seen in this trial" column in the detail view. pytest processes that use pygame ignore SIGTERM (SDL turns it into a quit event): a hung one needs `kill -9`.

Operator console (WP8.7; tested on the fake game, on the real game with a scripted model, and off-screen; real key events in a real window not yet tried): `harness/core/operator.py` holds the queue (`operator/inbox/`, one command per file, renamed into place; plain `operator/<kind>.txt` files are claimed by rename). Kinds: `pause`, `resume`, `step`, `release`, `press`, `hint`, `goals`, `side_goals`, `command`, `checkpoint_load`, plus `save.txt`. The loop's `_gate` handles them at each turn boundary and every 0.1 s while paused, never stepping the emulator. A burst of up to 12 manual presses is one turn record (`intervention.kind = "manual"`, empty prompt, `extra["manual"]` per press); operator actions before a turn are in `extra["operator"]`. `manual`, `goals`, `side_goals`, `command`, `hint` and `checkpoint_load` mark a trial assisted; pausing does not. Replay repeats manual presses and commands. CLI: `run --paused`, `python -m harness operator TRIAL_OR_RUN_DIR KIND [TEXT]`. Window keys: Space, N, F2 (arrows, Z, X, Enter, Backspace while playing), G, Shift+G, H, C, I (inspector), F5, F1. To add another editable list, add it to `GOAL_LISTS` in `loop.py`, `KINDS` in `operator.py`, `_operator_note`, `INTERVENTION_KINDS` / `ASSISTING_KINDS` in `runlog.py` and the window's `EDITORS`.

Save and quit (WP8.11; fake game and off-screen window only): operator kind `quit` writes a kept `manual_N.state` with sidecars at the next turn boundary (at once while paused), ends the trial as `stopped` and the run there, and does not mark it assisted; `interventions.jsonl` gets `save` and `quit` entries. Window key Ctrl+Q sends it, shows "Saving and stopping after this turn…", then a banner ("Stopped at turn N. Saved. This window can be closed." or the pass, budget or error version) that stays; Ctrl+Q after the end closes the window. `trial_end` also carries `last_turn`, `saved_turn`, `saved_file`, `quit`. Every `run` ends with `saves.closing_lines`: "Saved through turn N (file).", a "Lost:" line when turns were played after the newest checkpoint, and "To continue: <command>" built by `harness.__main__.continue_command` (same config and flags, `--resume` this run, no `--budget`, `--paused`, `--trials`, `--scenario`, `--fresh-memory`). `newest_checkpoint` prefers a numbered checkpoint to `latest.state` on a turn tie, so the line often names `turn_000050.state`. A run whose window is still open keeps its process alive after the trial has ended.

Operator commands for testing (WP2.10; each verified on the game's own screens and through a save, soft reset and Continue): `Gen3Adapter.operator_command(text)` runs `harness/gen3/cheats.py`: `help`, `give ITEM [N]`, `take ITEM [N|all]`, `bag`, `money [N|+N|-N]`, `flag NAME [on|off]`, `var NAME [VALUE]`, `heal`. They copy the game's own routines (`AddBagItem`, `RemoveBagItem`, `SetMoney`, `HealPlayerParty`), write through the new `Bridge.write_range` (EWRAM and IWRAM only, never the CPU bus), and change the game only while the mode is overworld, free and idle. Giving an item does not move the story (the parcel milestone follows the mart scene var); the result line says so. `gItems` entries are 44 bytes. After Continue on a saved game the "Previously on your quest" replay swaps another copy into the save block while the mode reads free (`gQuestLogState` 2 or 3): commands are refused then, and the facts read the replay's values, a gap that only matters after a Continue. The TM Case screen reads as `unknown`. Not offered: moving the player to another map, changing level or species.

People met (WP7.5, verified against frames in Pallet Town, the house, Oak's lab and Viridian Forest): the exploration memory keeps, per map, each scripted object seen on screen (by localId, with its last-seen position) and whether a script for it has started: A pressed at it, or a trainer who saw the player. The signal is `gSelectedObjectEvent` set and matching `gSpecialVar_LastTalked`; the game resets the former to 0 on every free frame, while the latter stays stale. Shown in the explored text as "People and things seen here" (at most 6, nearest first) and a not-talked-to count per other place; removed objects are hidden. The first talk gives the novelty token `talked:G.N:id`. Not marked: people a map script walks up to the player (Oak in the grass, the old man in Viridian City) and signs. The Gen 3 button text ends with one generic sentence about talking to people; no snapshot covers it. Fixture `tests/fixtures/people/near_bug_catcher.state`. When two packages add symbols, merge `tools/symbols_firered.txt` by hand and regenerate the table.

Core wiring (WP7.3): presets are `pixels_only`, `baseline` (now with `auto_advance_text`), `full` (every built switch that is not opt-in) and `text_only` (`full` without the screenshot). `ActResult.seen_text` is shown on the next turn under `dialog_text`. The loop reports what it is doing to an optional `observer` (see `Observer` in `loop.py`); observers only watch.

First real run (Nov 28, 2026, Qwen3.8-Flash-Next UD-Q4_K_XL on Strata, baseline, open run, 200 turns): no crash, 0 invalid replies of 200, 16.5 s per turn, `left_house` at turn 21, `starter_obtained` at 161, `rival_battle_done` at 181. 43 turns ended blocked; the model wrote a note on almost every turn. Strata reuses no prompt tokens between turns. Start the server with `strata launch --preset "Qwen Q4 128K RX6700XT" --no-tui`.

Agents in worktrees: a new worktree starts from `origin/main`, which can be behind local `main`, so run `git reset --hard main` in it before any work; use the main checkout's `.venv/bin/python` from the worktree root, set `POKEMON_ROM`, and symlink `vendor` (uncommitted) for the tests that read pret.

Knowledge base and reflection (WP8.1; tested with the fake adapter and scripted models, not yet with a real model): switches `knowledge_base` and `reflection` are opt-in and in no preset (`configs/kb_strata.toml` turns them on in place of notes). `KnowledgeBase` in `memory.py` (goals, named entries, `knowledge.json`), reply fields `goals` / `remember` / `recall`, `match_entries` (word overlap, the one function to swap for another search), `build_reflection_prompt`. A reflection is triggered by `ActResult.reflect` (the Gen 3 adapter sets "a battle ended"), a milestone, or `prompt.reflection_interval` turns; it runs at the start of the next turn and is logged in the previous turn's `extra["reflection"]`. Changes are logged in `extra["knowledge"]` with old and new text.

When the Gen 3 adapter asks for a reflection (WP2.11; each case driven through `act` on real battles except evolution, later trainers, doubles and Safari): `harness/gen3/battles.py` `BattleWatch` sees every settled reading and, at the first one after a battle, gives one reason or None: "you lost a battle", "a battle with a trainer ended", "a battle ended and one of your Pokémon fainted", "a battle ended and your team changed" (a level, a move learned or replaced, a species, the party grew, or the outcome was a catch), "a battle with something new ended" (a species not fought before in this trial). A plain wild battle asks for none: before this, 108 of 142 reflections in one night were one per wild encounter. Its state is in the adapter sidecar as `battles` (species fought are merged on a checkpoint load, like the exploration memory; `resume(keep_memory=False)` empties them). Running away in `mode_low_hp_battle` depends on the idle offset.

Commentary (WP8.4; tested with the fake game and scripted models, not yet with a real model): opt-in switch `commentary`, in no preset (`configs/kb_full_commentary_strata.toml`). The reply gains an optional `comment`, listed first; a comment that is not text is dropped and one over `prompt.comment_tokens` is cut, never costing the presses, logged in `extra["comment"]`. It is shown back in the history, carried by the observer's `reply` event, and drawn in purple in the watch window and viewer.

Watching (WP8.2; checked off-screen against the real model, the real window by the user): `python -m harness run ... --watch [--watch-speed X]` opens a window in its own process (`harness/live/`), fed by `WatchedBridge` (`harness/emu/watched.py`, paces the game for the eye and changes nothing in it) and the loop's observer. The right side is a scrolling log of the model's thoughts, one entry per turn. The window is resizable and F11 toggles full screen (WP8.5); the game keeps its 3:2 shape at a whole-number scale and all other room goes to text, which is wrapped and scrollable per panel (wheel over the panel, PgUp/PgDn for the thought log). Tab switches to a full-window detail view in three columns: what the harness sees, the goals and whole memory with changes in full, and the turns in full. `--watch` also turns on `model.stream`, so the reply is written into the log as the model produces it (WP8.3; `ModelClient.on_delta`, recorded in the run's `config.toml`); `--no-stream` keeps it off. `python -m harness view TRIAL_OR_RUN_DIR` steps through a finished trial with the same log and replays the model's memory as of the chosen turn from the recorded changes. Develop and test with `SDL_VIDEODRIVER=dummy`; never open a real window from an agent.

Other local models (WP6.1; command lines compared with the user's own launcher, no server started yet): `tools/serve_model.py list | show KEY | start KEY [--write-config]` serves one model from the user's llama.cpp registry on port 8081 and writes `configs/models/KEY.toml`; `tools/serve_model.md` has the details. It refuses when another model server is running or memory is short: only one model fits at a time, so stop Strata first. The registry, `/mnt/models` and the archive drive belong to the user and are read only.

Party row and info boxes (WP8.6; icons and team data checked by eye and against two real states, the window only off-screen): `TeamMember` in core; `Observation.team` / `opposing` filled by `harness/gen3/team.py` (the opposing side only while a battle is really running); icons are read from the ROM at run time by `harness/gen3/icons.py` (`adapter.icon(key)`, 32x32 RGBA PNG), sent once per trial as the observer's `icon` event and kept in `trial_N/icons/` (never committed). `turn_start` / `turn_end` carry `team` and `opposing`, `reply` carries the call's tokens and timings, and each turn record has `extra["team"]` and `extra["opposing"]`. The context window is asked of the server once (`ModelClient.context_window()`, `GET /models`, `meta.n_ctx`) and only with `--watch`. The window's model box uses server timings first and marks estimates with `~`.

Stuck detector (WP4.2): `StuckDetector(config.stuck).observe(turn, fingerprint, progress_tokens, skipped=..., actions=...)` once per prompt, returning a `StuckStatus` (level, events, nudge text). It never checks a help switch; the caller passes `nudge` to `build_prompt`, which applies the switch. Call `intervene(...)` on a hint or checkpoint load, and save `state()` with each checkpoint. A "stuck event" is one firing of a nudge, rethink or help request.

Turn loop (WP3.8, WP4.3): `harness.core.loop.run_trial(config, adapter, model, trial_log, scenario, seed=..., idle_frames=...)` plays one trial and finalises its log, returning a `TrialResult`. Each model call's seed is `call_seed(trial_seed, turn, attempt)`. An invalid reply is retried once, then the turn is skipped; five turns of model-server failure in a row end the trial as `error`. Checkpoints go to the trial's `checkpoints/` every `run.checkpoint_interval` turns and at each milestone, each with a `.loop.json` beside it. Operator interventions go through the trial's `operator/` folder (see the operator console, WP8.7). `tests/test_loop.py` has a fake adapter (`CorridorGame`) and a scripted model that other tests may reuse. Turn records carry an `extra` dict (model call details, stuck status, text seen while acting).

Runner and CLI (WP5.1): `python -m harness run CONFIG.toml [--scenario S1] [--trials N] [--preset NAME] ...`, `summary RUN_DIR`, `scenarios`, `replay TRIAL_DIR`, `compare RUN_DIR...`. `summary.json` is built only from the run folder, so it can be regenerated. A trial is counted toward the pass rate unless it ended in `error` or `stopped`, was assisted, or never finished. The result is split when some but not all counted trials passed; extra trials then run once. A trial's idle offset is a hash of its seed. Exit codes: 0 done, 1 replay diverged, 2 config, 3 unknown scenario, 4 adapter refused, 5 model unreachable, 130 interrupted. Each run folder also holds `run.json` (scenario, adapter identity, git commit).

Saves and resuming (WP5.2; tested on the fake game, on the real game with a scripted model, and on a checkpoint from a real run; not yet with a real model): `harness/core/saves.py`. `python -m harness run CONFIG --resume SOURCE [--fresh-memory] [--scenario S] [--budget N]`, `save SOURCE NAME [--force]`, `saves`. `checkpoints/latest.state` is rewritten every turn (about 8 ms, changes nothing in the game); numbered checkpoints come every `run.checkpoint_interval` turns (default 50) and at milestones. Each checkpoint has `.adapter.json`, `.knowledge.json`, `.notes.md` and `.loop.json` (with `state_sha1` and a `game` label) beside it. `operator/save.txt` or F5 in the watch window saves on demand (kind `save`, not assisted). Observer: event `checkpoint`; `trial_start` gains `first_turn`, `resumed_from`, `operator_dir`. A resumed trial continues the turn numbers, records `resumed_from` in `run.json`, `trial.json` and `start/source.json`, and replays from its own `start/` copy. `run.saves_dir` unset means `saves/` beside `runs_dir` (git-ignored). Optional adapter methods `resume` and `save_info` are described in `interfaces.py`. Untested: resuming a checkpoint taken mid-battle.

Seeds: there is one seed setting, `run.base_seed`; trial n samples with `base_seed + n`. The mGBA version goes into each run's `config.toml` through `write_config(..., provenance=...)`.

Note for WP3.2: `parse_reply` rejects any prose around the JSON object, so the model client must separate a model's thinking output from its reply before validation and log both.

### Phase 0: scaffolding

| ID | Package | Tier | Owns | Depends on | Done when |
| --- | --- | --- | --- | --- | --- |
| WP0.1 | Virtualenv, `pyproject.toml`, package skeleton, pytest config with the `rom` marker, boundary-import test | Orchestrator | project root, `tests/test_boundary.py` | none | `pytest -q` runs and the boundary test passes |
| WP0.2 | `interfaces.py`: Bridge and Adapter protocols, dataclasses for observation, facts, press, act result | Orchestrator | `harness/core/interfaces.py` | none | Types cover every field the spec names |

### Phase 1: bridge

| ID | Package | Tier | Owns | Depends on | Done when |
| --- | --- | --- | --- | --- | --- |
| WP1.1 | Prove the libmgba Python bindings build and load the ROM. Time-boxed to one day, then fall back to the Lua socket script | Orchestrator | `tools/setup_mgba.md` | WP0.1 | A script loads the ROM, steps 600 frames and saves a recognisable PNG |
| WP1.2 | `Bridge` implementation: step, press, memory reads, frame, save and load state, ROM identity | Opus | `harness/emu/bridge.py`, `tests/test_bridge.py` | WP0.2, WP1.1 | 1,000 scripted presses with none dropped or doubled; the same script twice gives byte-identical final frames |
| WP1.3 | Fetch pret `pokefirered` into `vendor/pret/`, find the symbol file for US v1.0, and write a script that turns named symbols into a Python address table | Sonnet | `tools/gen_symbols.py`, `vendor/pret/` | none | The table for an agreed symbol list is generated and each address is spot-checked in the emulator |

### Phase 2: state reader

| ID | Package | Tier | Owns | Depends on | Done when |
| --- | --- | --- | --- | --- | --- |
| WP2.1 | FireRed profile: address table, map names, ROM identity check | Sonnet | `harness/gen3/profiles/` | WP1.3 | Loading the wrong ROM is refused; location name is right in five different maps |
| WP2.2 | Save-block reader: pointers, position, facing, badges, money, flags | Opus | `harness/gen3/reader.py` | WP1.2, WP2.1 | Values match the screen before and after a map change |
| WP2.3 | Party decode, including encrypted and shuffled sub-blocks, plus battle data for the active and opposing Pokémon | Opus | `harness/gen3/party.py` | WP2.2 | Species, level, HP, moves and PP match the summary screen for at least three Pokémon; fixtures saved |
| WP2.4 | Game mode (battle, overworld, other), idle detection, and the text currently on screen | Opus | `harness/gen3/mode.py` | WP2.2 | Correct through a dialog, the start menu, a wild battle, a door transition and a cutscene; never reports idle while text is printing |
| WP2.5 | Character map and text decode (a pure function over bytes). Which text is on screen now belongs to WP2.4 | Sonnet | `harness/gen3/text.py`, `tools/gen_charmap.py` | none | Strings read from ROM decode to the names pret gives them; control codes and line breaks handled |
| WP2.6 | Facts block and milestone detection | Sonnet | `harness/gen3/facts.py`, `harness/gen3/milestones.py` | WP2.2 to WP2.5 | Facts print in the spec's format; each milestone fires once at the right moment |
| WP2.7 | `tools/play.py`: a window for playing by hand with live facts beside it, and keys to save and load states | Sonnet | `tools/play.py` | WP1.2 | The user can play from the bedroom to Route 1 and save a state |
| WP2.8 | Scripted save states: S1 to S4 starts plus fixture states (dialog open, start menu open, wild battle), with fast text and no battle animations | Opus | `tools/build_states.py`, `states/firered/`, `tests/test_states.py` | WP1.2 | Running the script twice gives identical states; each state's screenshot shows what its name says |
| WP2.9 | Phase test: hand play from Pallet Town through Route 1 and one wild battle, facts checked against the screen | Orchestrator with the user | none | all of phase 2 | Spec phase 2 done test passes |

The S5 state (Viridian City with the Pokédex) is made by the user in `tools/play.py`, or by extending the script if that proves practical. Reader packages WP2.2 to WP2.4 start once WP2.8 has produced states to verify against.

### Phase 3: minimal loop

| ID | Package | Tier | Owns | Depends on | Done when |
| --- | --- | --- | --- | --- | --- |
| WP3.1 | Probe Strata: does the ceiling model accept an image and a JSON schema over the OpenAI-compatible endpoint, and how fast is prompt processing | Sonnet | `tools/probe_model.py` | none | A written answer to both spec open questions, with timings |
| WP3.2 | Model client: one config block per model, images, schema where supported, seed, token counts and latency returned | Sonnet | `harness/core/model_client.py` | WP3.1 | Works against Strata and Ollama; a truncated reply is reported as truncated |
| WP3.3 | Reply schema, validation and the retry-once rule | Haiku | `harness/core/reply.py` | WP0.2 | Unit tests cover valid, malformed, over-12-press and truncated replies |
| WP3.4 | Press execution, settling, stop events and the feedback line | Opus | `harness/gen3/actions.py`, `harness/gen3/adapter.py` | phase 2 | Each stop event is shown to fire in the emulator; feedback lines match the spec's examples |
| WP3.5 | Config, help switches and presets | Sonnet | `harness/core/config.py` | WP0.2 | The three presets load; an unknown switch is an error |
| WP3.6 | Prompt builder in the spec's part order, honouring switches | Sonnet | `harness/core/prompt.py` | WP3.5 | Snapshot tests per preset; `pixels_only` contains no RAM-derived text |
| WP3.7 | Run log: run and trial folders, `turns.jsonl`, frames | Sonnet | `harness/core/runlog.py` | WP0.2 | A turn record holds every field the spec lists |
| WP3.8 | Turn loop | Orchestrator | `harness/core/loop.py` | WP3.2 to WP3.7 | 200 turns unattended, no crash, under 2% invalid replies, seconds per turn measured |

### Phase 4: memory and stuck handling

| ID | Package | Tier | Owns | Depends on | Done when |
| --- | --- | --- | --- | --- | --- |
| WP4.1 | Notes and six-turn history | Sonnet | `harness/core/memory.py` | WP3.8 | Notes are stamped, capped and survive a checkpoint reload |
| WP4.2 | Fingerprint recurrence, progress tracking and the level 1 nudge | Sonnet | `harness/core/stuck.py`, `fingerprint()` in the adapter | WP3.8 | Unit tests catch a two-step loop and do not fire during a long battle |
| WP4.3 | Checkpoints, typed hints and intervention logging | Sonnet | additions to `loop.py`, `runlog.py` agreed with the orchestrator | WP3.8 | A hint appears in the next prompt, labelled; the trial is marked assisted |
| WP4.4 | Log triage after each phase 4 run: where did turns go, what loops occurred, were notes wrong | Haiku | none (read-only) | a finished run | A short list of failure patterns with turn numbers |
| WP4.5 | Phase test: ceiling model on S1 and S2. Decide from WP4.4 whether summary, notes review or rethink are needed | Orchestrator | none | WP4.1 to WP4.3 | S1 and S2 each pass at least 2 of 3 trials |

### Phase 5: scenarios, trials and summary

| ID | Package | Tier | Owns | Depends on | Done when |
| --- | --- | --- | --- | --- | --- |
| WP5.1 | Scenario definitions, trial runner (seed, frame offset, split-result rule), `summary.json`, command-line entry point | Sonnet | `harness/core/runner.py`, `harness/__main__.py` | phase 4 | One command runs a named scenario for N trials and writes the summary; replaying a trial from its seed and offset reproduces it |

Phases 6 to 8 (model ladder, extra help, second ROM) are planned when phase 5 is done, from what the first runs show.

## For the orchestrator

- Brief each agent with the package ID, the files it owns, the spec sections to read, the interfaces it must meet and the done test. Point at this file and the spec; do not paste them.
- Start packages in parallel only when their owned files do not overlap.
- Review every returned package before marking it done. For anything that reads RAM, run it against the emulator yourself; an agent's report that it works is a claim, not a result.
- When a report shows the spec is wrong, fix the spec first, then the code.
- Steps that need the user: `sudo` installs, hand play for the phase 2 test, save states for S2 to S5, and any decision the spec marks as open.
