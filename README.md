# LLM Plays Pokémon

A Python harness that lets a local vision model play Pokémon FireRed on an in-process mGBA core. Every form of help the model gets (facts read from memory, a text map, a memory of its own, loop notices and so on) sits behind a config switch, so the same game can be played at different levels of help. The question it is built to answer is how small a model can be at each level.

The design is in `LLM Plays Pokémon Harness Spec (v0.2).md`. `AGENTS.md` is the working guide for anyone changing the code.

## What you need

- Linux and Python 3.12.
- A FireRed ROM of your own: US v1.0, game code `BPRE`, revision 0, SHA-1 `41cb23d8dccc8ebd7c649cd8fbb58eeace6e2fdc`. The ROM is not in this repository, and the harness refuses any other ROM.
- mGBA 0.10.5 with its Python bindings, built locally. `tools/setup_mgba.md` explains the build; `tools/build_mgba.sh` does it.
- A local model server with an OpenAI-compatible endpoint (llama.cpp, Strata or similar) serving a model that accepts images. The harness only talks to loopback or private-network addresses.

Set up the environment from the project root:

```
python3 -m venv .venv
.venv/bin/pip install Pillow cffi cached-property pygame pytest
tools/build_mgba.sh
```

Then put the ROM in the project root, or point `run.rom_path` in your config at it.

## Running

Everything goes through `python -m harness`, run from the project root.

```
.venv/bin/python -m harness scenarios                      # list the scenarios
.venv/bin/python -m harness run CONFIG.toml --watch        # play, with a window
.venv/bin/python -m harness run CONFIG.toml --scenario S2 --trials 3
.venv/bin/python -m harness summary RUN_DIR                # rebuild and print summary.json
.venv/bin/python -m harness view TRIAL_OR_RUN_DIR          # step through a finished trial
.venv/bin/python -m harness replay TRIAL_DIR               # re-run a trial without a model and check it against its log
.venv/bin/python -m harness compare RUN_DIR...             # a table across runs
.venv/bin/python -m harness run CONFIG.toml --story        # also write the story of the run (see below)
.venv/bin/python -m harness story TRIAL_OR_RUN_DIR         # print the story a run wrote
```

`configs/example.toml` documents every config key. The other files in `configs/` are working examples for one model. Run output goes to `runs/`, one folder per run, with every prompt and reply logged in `trial_N/turns.jsonl`.

Scenarios start from save states in `states/firered/` and pass on a milestone read from the game's memory, never from what the model says:

| Scenario | Starts | Passes when |
| --- | --- | --- |
| S1 `s1_leave_home` | In the bedroom after the intro | The player is outdoors in Pallet Town |
| S2 `s2_get_starter` | Outdoors in Pallet Town | The party holds one Pokémon |
| S3 `s3_first_battle` | In Oak's lab, starter just chosen | The rival battle is over |
| S4 `s4_pokedex` | In Oak's lab after the rival battle | The Pokédex is obtained |
| S5 `s5_first_badge` | In Viridian City with the Pokédex | The Boulder Badge is obtained |
| `open_run` | In the bedroom after the intro | No pass milestone; plays until the turn budget ends |

## Help switches

A config picks a preset under `[help]` and may turn single switches on or off by name.

| Preset | What the model gets |
| --- | --- |
| `pixels_only` | The screenshot and nothing read from memory |
| `baseline` | Screenshot, facts (location, position, party, money), on-screen text, feedback on its last presses, loop notices, notes, and plain text advanced for it |
| `full` | `baseline` plus a text map of the screen, a memory of where it has been, and menus picked by name (`menu_choice`, below) |
| `text_only` | `full` without the screenshot |

`menu_choice`: the model picks a menu entry by its name, `{"choose": "FIGHT"}`, and the harness moves the cursor and presses A; menus are shown as a plain list. Works in battles, the bag, the party, the start menu, yes/no questions, shops and the PC. Buttons still work. Needs `dialog_text`. On in `full` and `text_only` since Dec 1, 2026; `menu_choice = false` gives the buttons alone. `prompt.choice_types` (off) adds each move's type to the list; the screen shows only that of the move under the cursor.

Opt-in switches, in no preset:

| Switch | What it adds |
| --- | --- |
| `knowledge_base` | Goals and named memory entries the model writes itself, in place of notes |
| `reflection` | Extra calls at pauses (after a battle, at a milestone, when stuck) that ask the model to update its memory. Needs `knowledge_base` |
| `side_goals` | A second list beside the goals: things to look at on the way. Needs `knowledge_base` |
| `place_notes` | A short list of notes per place, added to one at a time and shown while the model is there. Needs `knowledge_base` and `ram_facts` |
| `commentary` | An optional comment in each reply, the model's own remarks for people watching |
| `pathfinder` | A "walk to (x, y)" action and a "go to a place by name" action: the harness finds the way and walks it, stopping for anything new. Go-to only knows places the player has already been and goes through one exit at a time. Needs `ram_facts` or the text map |
| `walk_around` | When an answer starts with direction presses and one of them is blocked before the last, the harness walks to where those presses would have ended, if that tile can be stood on and the way is short (at most presses × 2 + 4 steps, never through a door or over a ledge the presses would not have jumped). Needs `pathfinder`. Off by default. With `pathfinder`, the lists of things not yet tried also say what cannot be walked to from here and what is a long way off, and a walk that finds no way says why. |
| `explore_target` | One line naming where there is still something to find, as a tile to walk to: first a way out of the place that was seen and not used, then a side of the place not seen yet, then ground not walked, then the exit toward another place with something left. It keeps one target until it is reached. Strong help: a walker that only follows the line gets through the opening of the game. Needs `exploration_map` and `pathfinder`. |
| `visit_record` | After going through a door: how many times the place was visited and what the last visit there held, and a line of the last places in order when they keep changing. Never says where to go. Needs `exploration_map`. |
| `goal_check` | Under each goal that names coordinates, one line saying what is at them right now in the place the player is in, and in the place the goal is about ("In Route 1, (20,16) is where you last saw the boy, talked to once. You are in Pallet Town now."). Never says whether the goal is right. Needs `knowledge_base` and `ram_facts`. |
| `event_log` | A short list of the moments the game's own state changed (an item gained or gone, a battle with a trainer, a scene), each with the place, how long ago, and the text the game showed. Needs `ram_facts`. |
| `asked_line` | The newest thing the game asked or told the player to do, in the game's words, shown right before the goals while what was handed over with it is still held ("... Can I get you to take it to him?" You were given Oak's Parcel, which is still in your bag."). Needs `ram_facts`. |
| `goal_review` | In each reflection the model must answer keep, done or drop for every goal. A goal kept through 3 reviews with no progress needs a new plan to be kept again, or, with `prompt.goal_review_limit = "drop"`, cannot be kept: if the model still keeps it, the harness sets it aside and says so. Needs `reflection`. `prompt.goal_review_turns` (0): the keeps that reach the limit must also span this many turns. |
| `goal_ladder` | When the model is stuck, short closed questions about one old goal, with evidence from the game's record: is it done, is it blocked, is a step missing, is it too early, is it worded wrong. The answer changes the goal. Not yet shown to help. |
| `explore_action` | `{"explore": true}` walks the player to the nearest thing not yet explored. Strong help, so it is offered only for a few turns after a stuck notice, and one walk uses it up. Not yet run with a model. |
| `thinking_on_demand` | The model thinks only on a turn that shows a notice or follows an invalid answer; `model.thinking_max_tokens` stops a thinking call that runs on and asks again without thinking. |

### The model's memory (with `knowledge_base`)

- **Goals** are the model's own list. A goal it drops while rewriting the list moves to "goals set aside" (at most 8), unless the new list only rewords it.
- **Pinned goals** are yours: set them with P or `operator ... pinned`. They stay above the model's goals until you take them off.
- **Entries** are named notes the model writes. Each may say what it rests on: `saw`, `told` or `guess`. Guesses are shown apart, with the turn they were written, until the model confirms them.
- **Place notes** (switch `place_notes`) are a list per place that is only added to, so a new note cannot wipe out an old one.
- An entry that only repeats what the Facts already show every turn, such as current HP, is refused, and the model is told (`prompt.knowledge_restate_share`, 0 turns this off).

### Goals that stay true, and what happens when the model goes in circles

Each goal shows where and when it was written, for example `(written in Pallet Town, turn 34)`, and after `prompt.goal_stale_turns` turns (60) unchanged, `still not done?`. A reply may carry `"done": ["..."]` to take a finished goal off for good; a goal merely left out of `goals` is set aside and can be taken up again. The model is asked whether a goal is finished after a turn that showed text or changed place, in every reflection, and in notices.

With `loop_detection`, a nudge fires when the same situation recurs, and an area notice when nothing new has been met for 12 turns. When the third notice comes within 30 turns (`stuck.escalation_notices`, `stuck.escalation_turns`) the notice becomes an escalation: it states how many notices were ignored, how often the last 30 turns went between the same places, the actions repeated most, and the goals with their ages, and asks which goal is finished or wrong. With `reflection` it also starts a reflection built around those questions. The harness never removes a goal itself.

The exploration text counts how often each door has been used ("You have gone through this door 12 times in the last 14 turns; it leads to X and back."), shows the first thing each person said next to them, with the name the game itself printed if there was one (`spiky-haired boy "BLUE"`), and, when nothing is left to try in the current place, names other visited places that still have something untried.


### Menus as they look on screen

Menus that are a grid on screen are shown to the model as a grid, with `>` at the cursor:

```
What will CHARMANDER do?
  FIGHT    > BAG
  POKéMON    RUN
```

The bag text names the open pocket with the arrows the screen shows (`Bag pocket: < KEY ITEMS >`), and the feedback says when a press changed the pocket.

### Replies with text around the JSON

A model that thinks out loud before its answer used to lose the turn. A reply that holds exactly one complete JSON answer, after a sentence or inside a code fence, is now used, and the turn record is marked `reply_rescued` so strict format compliance can still be counted. Set `reply_rescue = false` under `[prompt]` for the strict rule.

A reply that asks for more than 12 presses is used up to the limit (whole actions only) and the model is told how many were used. It used to cost a second model call.

A turn that is skipped says why: a server that did not answer is reported as that, not as a bad reply.

## The story of a run

To leave a run going overnight and come back to a short account of it, start it with `--story` (or `[story] enabled = true`). After every 50 turns (`story.interval_turns`) and at each milestone, the model that is playing is asked, between turns, to write a few plain sentences about the stretch: what happened, with numbers where they matter, and how much time was lost. The entries are appended to `trial_N/story.md` (oldest first, newest last) and, with the full prompt, the raw reply and the call's tokens and time, to `trial_N/story.jsonl`. A story call is shown a compact digest of the stretch (runs of similar turns are folded into one line) and the last few entries; it presses nothing, the playing model never sees the story, and a run with the story on plays exactly like one without it. A call that fails is logged and skipped, and the next entry covers those turns too.

```
.venv/bin/python -m harness story RUN_OR_TRIAL_DIR                     # print the story
.venv/bin/python -m harness story TRIAL_DIR --digest-only [--prompts]  # what the model would be shown; no model call
.venv/bin/python -m harness story TRIAL_DIR --rebuild CONFIG.toml      # write the story from turns.jsonl, with the model in CONFIG
    ... --out DIR                                                      #   into DIR instead of printing
    ... --write                                                        #   into the trial folder (an old story is kept aside)
```

`--rebuild` works on a trial that is still running or ran without `--story`, and follows `resumed_from` back through earlier runs that still exist, so a game played over several runs reads as one story. `--interval N` changes the stretch length and `--partial` also writes the turns after the last whole stretch. A run resumed with its memory continues the story it came from (the checkpoint's `.story.json`); `--fresh-memory` starts it empty. In the watch window and the viewer, S opens the story, and a line in the status bar says when a new entry arrives.

## Watching a run

`--watch` opens a window that shows the game, the party, the model's goals and its thoughts as it writes them. `--watch-speed X` sets the game speed (default 2, 0 for as fast as possible). `--paused` holds the run before its first turn.

When the game shows text, the DIALOGUE panel under the party row shows the conversation box by box as it goes by and keeps the last one on screen until the next begins; Tab shows every text seen in the trial with its turn. Before a finished text box is advanced, by the model or for it, the picture is held long enough to read it: `--watch-read-speed CPS` sets the reading speed in characters a second (default 25, between 0.8 and 4 seconds a box, shorter above speed x2, none at the fastest speed; 0 turns the pauses off). The pauses never change the game, and there are none for your own presses after F2. Battle messages that advance by themselves cannot be held; they appear in the panel as they pass.

### Keys in the watch window

| Key | What it does |
| --- | --- |
| Space | Pause or resume the run. It holds before the next turn |
| N | While paused: play one turn, then pause again |
| F2 | Take the controls (this pauses the run), and give them back |
| G | Edit the model's goals. Enter starts a new line, Ctrl+Enter or Ctrl+S saves, Esc cancels. Every editor (G, Shift+G, P, H, C) has a caret: arrow keys, Home and End, Ctrl+Left and Ctrl+Right for a word, Delete, Ctrl+V to paste where the clipboard can be read, and a click to place it |
| Shift+G | Edit the model's side goals (runs with the `side_goals` switch) |
| P | Edit the pinned goals: goals only you can set or take off. The model sees them above its own goals and cannot change them |
| H | Type a hint for the model. Enter sends. It is shown for the next 3 turns (`hint_turns` under `[prompt]`) |
| C | Type a testing command for the game. Enter sends, and the answer is shown; `help` lists the commands |
| I | Inspector: the last turn's exact prompt, the raw reply, each model call's numbers, the presses and the stuck detector's status |
| S | Story: the model's short account of each stretch of play, newest at the bottom (runs with `--story`) |
| Tab | Detail view: the whole window shows the text in full. Tab again to leave |
| F5 | Save: a checkpoint at the end of this turn, or at once while paused |
| Ctrl+Q | Save and stop: a checkpoint at the end of this turn (at once while paused), then the run ends. Once the run is over it closes the window |
| + / - | Faster / slower. Reading pauses on text get shorter above x2 and stop at the fastest speed |
| F11 | Full screen on and off. The window can also be resized |
| Mouse wheel | Scroll the panel under the pointer |
| PgUp / PgDn | Scroll the thought log, or the column under the pointer in the detail view |
| Up / Down, Home / End | Scroll that panel by three lines; jump to its oldest or newest line |
| [ / ] | Detail view: choose the previous or next column |
| F1 | Show the key list |
| Esc | Cancel an open editor; give the controls back while playing; otherwise close the window. The run goes on |

While you hold the controls (after F2):

| Key | Game button |
| --- | --- |
| Arrow keys | Up, Down, Left, Right |
| Z | A |
| X | B |
| Enter | START |
| Backspace or right Shift | SELECT |

Up to 12 of your presses in a row are logged as one turn. The model's next prompt says that a human took the controls and what was pressed.

### Keys in the viewer (`python -m harness view`)

| Key | What it does |
| --- | --- |
| Left / Right | Previous / next turn |
| PgUp / PgDn | Ten turns back / forward |
| Home / End | First / last turn |
| A number, then Enter | Jump to that turn |
| Space | Play through, about one turn a second |
| S | Story: the entries written up to the turn shown |
| Tab, I, F11, [ / ], mouse wheel, F1 | As in the watch window |
| Esc | Close |

### The same controls from a shell

Everything the window can do also works without it:

```
.venv/bin/python -m harness operator RUN_OR_TRIAL_DIR pause
.venv/bin/python -m harness operator RUN_OR_TRIAL_DIR step
.venv/bin/python -m harness operator RUN_OR_TRIAL_DIR resume
.venv/bin/python -m harness operator RUN_OR_TRIAL_DIR press UP UP A
.venv/bin/python -m harness operator RUN_OR_TRIAL_DIR release
.venv/bin/python -m harness operator RUN_OR_TRIAL_DIR hint "Try the door on the left."
.venv/bin/python -m harness operator RUN_OR_TRIAL_DIR goals "Reach the next town" "Heal first"
.venv/bin/python -m harness operator RUN_OR_TRIAL_DIR side_goals "Read the sign by the pond"
.venv/bin/python -m harness operator RUN_OR_TRIAL_DIR pinned "Catch new kinds of creature when you meet them"
.venv/bin/python -m harness operator RUN_OR_TRIAL_DIR command give potion 2
.venv/bin/python -m harness operator RUN_OR_TRIAL_DIR load turn_000150.state
.venv/bin/python -m harness operator RUN_OR_TRIAL_DIR save my-save-name
.venv/bin/python -m harness operator RUN_OR_TRIAL_DIR quit
.venv/bin/python -m harness operator RUN_OR_TRIAL_DIR status
```

`press` pauses the run first; `release` ends your burst of presses, and `resume` lets the model play again. Goals take one goal per argument, at most 5. `pinned` with no text takes all pinned goals off. `quit` saves and stops the run after the turn being played.

### Testing commands

These change the game directly. They are for testing the harness, not for measured runs. They work only while the player stands free in the overworld; anywhere else they are refused with a message.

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

Giving an item does not move the story by itself. For example, Oak's Parcel in the bag does not set the scene variable the game uses to know the parcel was handed over; the command's answer says so when that applies.

### What counts as assisted

A trial in which a human gave a hint, pressed buttons, edited goals (pinned goals included), ran a testing command or loaded a checkpoint is marked assisted and left out of pass rates. Pausing, stepping, saving and quitting do not mark it.

## Saves and resuming

A run saves a checkpoint every 50 turns and at every milestone, and rewrites `checkpoints/latest.state` after every turn, so a stopped run loses at most the turn in progress.

To stop a run, press Ctrl+Q in the watch window or Ctrl-C once in the terminal: both finish the turn being played and save it. A second Ctrl-C stops at once and loses only that turn. However a run ends, its last lines say what is on disk and how to go on:

```
Saved through turn 1845 (trial_1/checkpoints/manual_001845.state).
To continue: .venv/bin/python -m harness run configs/kb_full_explore_strata.toml --resume runs/... --watch --story
```

```
.venv/bin/python -m harness save RUN_OR_TRIAL_DIR NAME     # keep a checkpoint under a name
.venv/bin/python -m harness saves                          # list the named saves
.venv/bin/python -m harness run CONFIG.toml --resume NAME  # continue from it
```

`--resume` also takes a `.state` file, a trial folder or a run folder (its newest checkpoint). The config may name a different model or different switches than the run that made the save. The model's memory (and, with `--story`, the story so far) comes along by default; `--fresh-memory` starts it empty. Turn numbers continue from the save.

## How the text map is drawn

`[prompt] map_style` picks how the text map of the screen is written. Every style holds the same tiles; they differ in how easily a model reads them.

| Style | What it looks like |
| --- | --- |
| `grid` (default) | One character per tile, in rows. |
| `spans` | One line per row, as runs of the same tile with their x range. |
| `sparse` | The ground, and one line per rectangle of anything else. The fewest tokens. |
| `rays` | `spans`, plus what lies along the four straight lines from the player, with step counts. |
| `cells` | Each tile as its symbol and x. |
| `compass` | `spans`, with each thing's offset from the player ("door (6,7) [1 up]"). |

`tools/probe_map.py CONFIG --style all --n 8 --json OUT` asks a model questions with known answers about real maps in each style. Gemma 4 12B answered 92% right with `rays`, 85% with `compass`, 84% with `spans`, 80% with `sparse`, 73% with `grid` and 70% with `cells` (423 questions a style), so the ladder configs use `rays`. `tools/probe_vision.py CONFIG --json OUT` asks the same kind of question with the screenshot alone, the text alone, both, and a screenshot that contradicts the text, to see whether a model uses the picture.

## Results

```
.venv/bin/python -m harness results runs --probes probes --out results.md --html results.html
```

writes one page from the run folders: how far each model got, every game with its milestones by turn, how the model and harness behaved (skipped turns, notices, thinking, time), and the probe scores. `--since YYYYMMDD` leaves out older runs. The configs named `configs/ladder_*.toml` give every model the same help, so their rows can be compared.

## Short tests from saves (the bench)

A full game from the bedroom takes an hour of a local model and gives one sample, and the same model with the same help can get its starter at turn 27 or at turn 176 depending on the seed. The bench tests one thing at a time from a real save, several seeds each:

```
.venv/bin/python tools/bench.py list
.venv/bin/python tools/bench.py run configs/bench_12b_base.toml configs/bench_12b_choice.toml --group battles --seeds 3
.venv/bin/python tools/bench.py report runs/bench
```

Battles (B1 to B7: the lab rival, wild battles at full and at low HP, the Route 22 rival, a forest trainer, Brock) pass when the battle is won and fail at once when it is lost. Errands (E1 to E6: carry the parcel back, let go of a goal about someone who left, find the Mart, get the starter, heal, leave the city north) pass on a milestone or a place reached. Runs go to `runs/bench/`; a run stopped halfway picks up where it left off; the report is a table of passed/trials with the median turns.

## Leaving a run alone

For a run left overnight, set `outage_wait_s = 1800` under `[model]` in the config. A turn's model call that fails because the server is down or restarting is then tried again, with the same seed, for up to that many seconds before the turn is given up. Without it a failed call skips the turn, and five skipped turns in a row end the run. Either way the game is saved after every turn, so `--resume` continues from where it stopped.

## Reading a run for problems

A turn record holds the whole prompt, so a run is too long to read turn by turn. This boils it down to one short block per turn (where the player was, what the model asked for, what ran, what the harness told it, its reasoning and its memory changes), split into files of a readable size:

```
.venv/bin/python tools/audit_turns.py digest runs/<run> /tmp/audit --parts 5
.venv/bin/python tools/audit_turns.py show runs/<run> 1377 prompt
```

`digest` follows a resumed run back through the runs it was resumed from, so one command covers a whole game. `show` prints one turn's exact prompt, reply, facts or extra data. Most of what is wrong with a harness shows up here and not while watching: the first read of 1,935 turns found the "stuck in this area" notice silent for hundreds of turns, and lists that kept pointing the model at places it could not reach.

## Tests

```
SDL_VIDEODRIVER=dummy .venv/bin/python -m pytest -q
```

Tests that need the ROM or the emulator skip themselves when either is missing. The full suite takes several minutes.

## Layout

```
harness/core/   the turn loop, prompts, memory, logging, runs; knows nothing about Pokémon
harness/emu/    the mGBA bridge
harness/gen3/   everything that knows the game: reading memory, text, the map, pressing buttons
harness/live/   the watch window and the viewer
configs/        example configs
states/firered/ scenario start states
tools/          scripts run by hand: manual play, state builders, model server helpers
tests/          unit tests and fixtures captured from the game
```
