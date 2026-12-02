# LLM Plays Pokémon: Harness Spec (v0.2)

Nov 23, 2026 · @Rune

## Summary

The harness lets a local model play a Gen 3 Pokémon game on an in-process mGBA core, with every form of help behind a switch. That lets the experiment measure how small a model can go at each level of help. Version 1 targets FireRed, gives the model a screenshot plus RAM-derived facts each turn, and runs unattended.

| Decision | Choice | Status |
| --- | --- | --- |
| Games in scope | Gen 3 only: Ruby, Sapphire, Emerald, FireRed, LeafGreen | Decided |
| Observation | Screenshot and RAM state together | Decided |
| Autonomy | Fully autonomous; a human may step in when it is fully stuck | Decided |
| Guides | None in the prompt; the model learns as it goes | Decided |
| Hardware | Radeon RX 6700 XT, 12 GB VRAM, 125 GB RAM, Linux | Decided |
| Largest model | Qwen3.8-Flash-Next through Strata, about 20 tokens/s | Decided |
| First game | FireRed, US v1.0 (`BPRE` rev 0, SHA-1 `41cb23d8dccc8ebd7c649cd8fbb58eeace6e2fdc`) | Decided; matches the ROM on disk |
| Emulator | libmgba driven in-process from Python | Decided; build to be proven in phase 1 |
| Language | Python | Decided |
| Start point | Save state after the intro | Decided |
| Trials | 3 per model, preset and scenario; 2 more when the result is split | Decided |

## Changes from v0.1

1. The emulator bridge is in-process libmgba, not mGBA-http. The Lua socket script stays as the fallback.
2. Every model, preset and scenario combination runs several trials and reports a pass rate.
3. Game mode and "player has control" are a phase 2 deliverable, not an open question. Settling uses the same signals.
4. Dialog text from RAM is a version 1 help switch.
5. The prompt puts stable parts first and facts last, so the runtime can reuse its cache.
6. The reply cap is 300 tokens, not 150.
7. Stuck triggers count recurring states and use a wider definition of progress.
8. The spec states what help switches control and what `pixels_only` keeps.
9. Scenario save states use fast text and no battle animations.
10. Phase 4 starts with notes and history only. Summary, notes review and rethink are added when logs show the need.

## Goals and non-goals

Version 1 is done when one command runs a fixed scenario unattended for a set number of trials and writes a result that can be compared across models.

Goals:

- Run a local model through a Gen 3 game for hours without supervision, with every turn logged.
- Put each form of help behind a config switch, so runs at different help levels compare cleanly.
- Swap models by changing one config value.
- Start runs from fixed save states and detect milestones from RAM.
- Make every trial replayable from its logged seed and frame offset.
- Keep all game knowledge in one adapter, so a second Gen 3 game is a new profile and not a rewrite.

Non-goals for version 1:

- Games outside Gen 3, or emulator cores other than mGBA.
- Beating the game. The first badge is the stretch target.
- Fine-tuning or training a model.
- A pathfinder, exploration map or tile grid. These come in later phases.
- A live dashboard. Logs and frames on disk are enough to start.
- Walkthrough or strategy text in the prompt.

## Architecture

The harness has one boundary that matters: a generic core that knows nothing about Pokémon, and a Gen 3 adapter that knows nothing about models. Supporting another game family later means writing another adapter.

&#91;embedded content: harness architecture · generic core, Gen 3 adapter, and what each talks to\]

The core asks the adapter for an observation and hands it actions. Only the adapter talks to the emulator bridge, and only the model client talks to the model server.

**Adapter interface.** The turn loop calls five methods. The runner also calls a few run-control methods (list scenarios, start a scenario, save and load a checkpoint, describe the ROM), because the core never touches the emulator itself. The exact signatures are in `harness/core/interfaces.py`.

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

The harness loads the mGBA core as a library and steps it frame by frame from Python. The emulator only advances when the harness tells it to, so it is paused during every model call and every run is deterministic. All calls sit behind one `Bridge` class, so another bridge can replace it without touching the rest.

| Need | Bridge call | Note |
| --- | --- | --- |
| Advance time | `step(frames)` | Runs as fast as the CPU allows; no real-time wait |
| Press buttons | `press(button, hold_frames, release_frames)` | Sets keys, steps, clears keys, steps |
| Read memory | `read8`, `read16`, `read32`, `read_range` | Direct from the core; use `read_range` for whole structs |
| Screenshot | `frame()` | Read from the video buffer in memory; no disk round trip |
| Save and load state | `save_state(path)`, `load_state(path)` | Fixed starts and checkpoints |
| Identify the ROM | `game_code()`, `rom_sha1()` | Refuse to run on an unknown ROM |
| Count frames | `frame_count()` | Logged per turn |

Constraints:

- **Bindings.** mGBA's Python bindings are not a routine install. They are built from the official source at tag 0.10.5 with a six-line header patch; `tools/setup_mgba.md` has the steps. This was proven in phase 1.
- **Save states are tied to the core version.** Pin the mGBA version in the ROM profile and record it in every run config.
- **No window during runs.** Nothing is drawn on screen while a model plays; frames are written to the run folder. A small manual-play tool, `tools/play.py`, opens a window for playing by hand. It is built in phase 2 for checking facts against the screen and for making save states.

**Settling.** After each press the bridge steps frames until the adapter reports the game is idle, with a cap. Idle means the player is not mid-step, no text is being printed and no screen transition is running. These signals come from RAM, not from comparing screenshots, because idle animations change pixels and half-printed dialog does not change state.

Fallback: if the bindings cannot be made to work, run mGBA's Qt build with a custom Lua socket script that implements the same `Bridge` interface. Frame-advance callbacks in Lua keep press timing exact. mGBA-http is not used.

## Observation

Each turn the model gets one screenshot and one block of text facts read from RAM. Either can be switched off.

**Screenshot.** The native frame is 240×160. The harness upscales it 3× with nearest-neighbour to 720×480 before sending, since small vision models read enlarged pixel art better. A coordinate grid overlay is available as a switch and is off by default.

**Facts from RAM, version 1:**

| Field | Example | Note |
| --- | --- | --- |
| Location | Pallet Town | Map group and number mapped to a name |
| Position and facing | x=6, y=8, facing up |  |
| Game mode | battle, overworld (free to move), or other | See below |
| Party | Charmander Lv 7, HP 18/23, moves and PP | One line per Pokémon |
| Battle | Opponent species, level, HP percent | Only while in battle |
| Badges and money | 0 badges, 3000 |  |
| Progress flags | Has Pokédex, starter chosen | Also feed milestone detection |
| Dialog text | "OAK: Hey! Wait! Don't go out!" | Behind the `dialog_text` switch |

**Game mode.** Three modes, all from RAM:

- **battle**: a battle is running.
- **overworld**: the overworld is showing and the player has control.
- **other**: everything else, including dialogs, menus, cutscenes and transitions.

The exact signals (main callbacks, the script and field-control lock, battle flags) are confirmed against pokefirered in phase 2. Stop events, settling, the fingerprint and the feedback line all depend on this, so phase 2 is not done until it is reliable.

**Dialog text.** The harness decodes the game's text buffers with the Gen 3 character map and includes the text currently shown: dialog boxes, questions with their options, battle messages, and menus with a `>` marking the entry under the cursor. This separates "cannot read the pixel font" from "cannot play", which would otherwise look the same in the results. A menu that is a grid on screen is shown as a grid, one line per screen row with `> ` at the cursor (the battle action and move menus, the party menu, the naming keyboard), and the bag text names the open pocket with the arrows the screen shows. Listing the 2×2 battle menu as a column cost a real run ten turns of pressing DOWN to reach BAG.

Not in version 1:

- **Tile grid** (walkable, wall, door, grass, NPC around the player). It is the most work to extract and the biggest help with navigation, so it is the first later addition.
- **Menu cursor position.** The screenshot carries it; add it if logs show menus are a common failure.

**Where addresses come from.** Take every address and struct offset from the pret decompilation projects (pokefirered, pokeemerald, pokeruby) and their symbol files. Do not copy them from forum posts. Two Gen 3 traps:

- FireRed, LeafGreen and Emerald move the save blocks around in RAM during play. Read through the save-block pointers every turn and never cache an absolute address.
- Party data is partly encrypted. Level, HP and status sit in the plain part of each party entry. Species and moves sit in sub-blocks that are encrypted and shuffled per Pokémon, so the reader must decode them. Battle data for the active Pokémon is held separately and is not encrypted.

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
- At most 12 presses per turn in total. A reply with more is not invalid: the actions are used in order while the running total stays within 12, an action is never cut inside (a walk counts as one), the rest are dropped, the turn record says `extra["presses_cut"]` and the next feedback line says how many were used. Only a first action that alone is over 12 is invalid. (Until Nov 29, 2026 any total over 12 cost a second model call: 19 of 2,348 logged turns, and the retry often dropped the goals the first reply carried.)
- `reasoning` comes first so the model thinks before it commits to actions.

**Turn loop:**

1. Read facts from RAM and take a screenshot.
2. Compare with the state before the last action and write the feedback line.
3. Check milestones and the stuck detector.
4. Build the prompt and call the model. The emulator does not advance during the call.
5. Validate the reply. On an invalid reply, retry once, then skip the turn and log it. A skipped turn says why in the next feedback and in the history: a server failure is worded as one ("The model server did not answer, so nothing was pressed."), a reply that was not JSON alone is told to reply with only the JSON object. A reply that is not JSON alone but holds exactly one complete JSON object with a `reasoning` field (a sentence of thinking first, or a code fence after it) is used and the turn record is marked `reply_rescued`: in the Nov 29, 2026 overnight run 50 of 77 replies rejected as not JSON were of this kind, most of them on hard turns, because with thinking off the model has nowhere else to reason. `prompt.reply_rescue = false` keeps the strict rule. A broken, cut off or ambiguous reply (two objects) is never repaired.
6. Execute presses one at a time. After each, step until the game settles and check the stop events.
7. Log the turn.

**Stop events.** Queued presses must never act on something the model has not seen, yet ordinary sequences must run to the end, because each model turn costs 10 to 20 seconds. Any of these drops the remaining presses and ends the turn:

- `mode_changed`: the game mode changed. A battle started or ended, a dialog or menu opened from the overworld, or control returned to the player.
- `map_changed`: the map changed, by a door, stairs or walking across a map edge.
- `blocked`: a direction press in the overworld left the position unchanged. With the text map on (`tile_grid`), the feedback adds one sentence saying what stood in the way, in the text map's words, for example "A ledge is in the way at (34,12): it can only be jumped down from above." Presses are held long enough (12 frames) that a press in a new direction turns and steps, so turning alone counts as blocked. The rest of that move is dropped. If the next requested press is not a direction, the sequence carries on from that press and does not stop: walking into a person and then pressing A is how a player talks to them, and the first run with the knowledge base lost that A twice. A run logged before this change (Nov 28, 2026) can replay differently on such a turn.
- `dialog_changed`: something new appeared that needs a decision. A question (yes/no or a choice box), or a menu or screen appearing after text.
- `walk_failed`: a `walk_to` or `go_to` (switch `pathfinder`) could not start (text, a menu or a battle is on), its target is not in this place, no way was found, or it ran into the 64-step cap. A walk cut short by anything else ends with that event.

These carry on without stopping: walking, moving a cursor within one menu, pages of an ordinary dialog, battle messages, choosing FIGHT and then a move, and backing out of menus with B. The full table is in the docstring of `harness/gen3/actions.py`.

Stop events are always active. They are harness behaviour, not a help switch.

**Text seen while acting.** Text that appears and goes by during a press sequence, such as "RATTATA used TAIL WHIP!", is collected and shown on the next turn under the dialog-text switch. Without it the model would never see what happened in a battle turn.

**Feedback line.** The harness states what happened so the model does not infer it from pixels. Examples:

- "Moved 3 of 5 steps up, then blocked at (6,4)."
- "Pressed A: a dialog opened."
- "Nothing changed after A, A, A."

## Prompt and memory

The prompt has the same parts in the same order every turn, ordered from least to most often changed so the runtime can reuse its cache. Only the harness can write the facts.

| # | Part | Written by | Changes | Size target |
| --- | --- | --- | --- | --- |
| 1 | Rules: buttons, reply format, "your memory of this game may be wrong; trust what you observe" | Fixed text | Never | About 300 tokens |
| 2 | Summary of older turns | Model, on request | Every 20 turns | About 200 tokens |
| 3 | Notes: current goal, things tried, things learned | Model | When a note is added | Capped at 600 tokens |
| 4 | Last 10 turns (`prompt.history_length`): actions, feedback and, under `dialog_text`, the text that went by in each turn (cut at 80 tokens, repeats shown as "the same as turn N"). During a battle the list reaches back to the battle's start, up to 20 turns (`prompt.episode_history_length`), with a line saying how many earlier turns are left out. No images | Harness | Every turn, appended | About 250 tokens in the overworld, up to about 1,250 in a 20-turn battle |
| 5 | Facts from RAM | Harness | Every turn | About 200 tokens |
| 6 | Current screenshot and the feedback for the last action | Harness | Every turn | One image |

Size targets are starting guesses to tune in the first runs.

**Notes.** The notes live in `notes.md` in the trial folder.

- The model adds a note through the `note` field of its reply.
- The harness stamps each note with the turn number and location.
- When the notes pass the cap, the harness drops the oldest. A later option replaces this with a call that asks the model to rewrite them shorter.

**Added only when logs show the need.** Each is a separate model call and costs time at 20 tokens/s, so each is built after the first phase 4 runs and gets its own switch:

- **Summary.** Every 20 turns the model folds the turns leaving the window into the running summary.
- **Notes review.** Every 50 turns the model sees the facts and the notes side by side and marks notes that are contradicted or stale. This guards against a wrong belief being written once and trusted forever.

**Knowledge base.** Added after the first real run, which showed the notes failing as memory: the model wrote a status line on 131 of 132 turns, so the cap kept only the last 20 turns and nothing durable survived. The knowledge base is the stronger form of memory, behind its own switch (`knowledge_base`). A config turns on notes or the knowledge base, not both.

The principle is that the model builds its own knowledge by playing, as a person does. The harness never puts game knowledge into it. A model that believes something wrong about the game can find out and correct the entry.

- **Goals.** A short ordered list of what the model is trying to do, such as "get the badge from the gym in this city". At most 5 lines. The model replaces the whole list when it changes. Always shown.
- **Entries.** Each has a name and a text of a sentence or two, such as `fire against water: not very effective, seen with Ember on Squirtle`. Writing to an existing name replaces it. Writing an empty text deletes it. The model chooses the names; the prompt suggests kinds of things worth keeping (how the game works, creatures, places, people, things to do later) without naming any.
- **What an entry rests on.** A `remember` item may carry `basis`: `saw` (it happened on screen), `told` (a person or a sign said it) or `guess` (the model's own inference). It is optional, and a missing or unknown value means none and never makes a reply invalid. Entries with basis `guess` are shown apart, under "Things you guessed, not yet checked", with the turn they were written, and the reflection asks which have been confirmed or shown wrong. The reason is the Nov 28 to 29 run: guesses went in as facts ("I now have a second Pokémon" after a character demonstrated a catch) and only one entry was ever deleted. A stated confidence was considered and not built: a small model's "how sure" is unlikely to track whether it is right, while where an entry came from is something it can answer. The share of `saw` entries that turn out false is a number to compare models by.
- **Entries that restate the facts are refused.** In the same run 59 of 172 entry writes copied the party's HP and moves out of the Facts block. A write whose words and numbers mostly occur in the facts shown on that turn (`prompt.knowledge_restate_share`, 0.5; 0 turns it off; nothing happens while the facts are not shown) is refused, logged as a change of kind `refused` with its share, and the model is told on its next turn. At 0.5 the rule refuses 52 of those 59 and none of the lessons worth keeping; it does not catch "I am currently at x, y" inside a longer entry, which place notes address instead. The memory guide also says that where memory and the Facts disagree, the Facts are right. A refused rewrite of an entry that exists tells the model that the old text is still in memory and that writing the name with an empty text removes it.
- **Entries carry the place they were written in.** Coordinates start again in every place, and in a real run an entry "exit north at (7,1)", written inside a gatehouse, steered the model toward (7,1) of the forest beyond it for about 300 turns. Each entry stores the location label of the turn that wrote it and, under `ram_facts`, the prompt shows it beside the entry ("written in <place>, turn N"); the memory guide says to write a place's name with any coordinate.
- **Place notes** (switch `place_notes`, needs `knowledge_base` and `ram_facts`). A reply may carry `place_note`, one lasting thing about the place the player is in. It is added to that place's list and never replaces it: a rewording replaces the note it rewords, and past 10 notes the oldest is dropped. The list is shown, numbered, only while the player is in that place. A reflection may send `drop_place_notes` with the numbers of wrong notes. The reason: every write to an entry replaces it, and in the real run a forest entry that held two trainers' positions and a direction was replaced by the player's current position.
- **Writing.** The reply gains two optional fields: `goals` (the new list) and `remember` (a list of `{"name", "text"}`). The `note` field is not offered when the knowledge base is on.
- **Nothing is dropped silently.** There is a cap on stored entries (start at 200 entries, 60 tokens each). When it is reached, a new entry is refused and the feedback says so; the model has to delete something.
- **What is shown each turn** (budget about 600 tokens): the goals; then the entries that match the present situation; then the names of the other entries, so the model knows what it has. The reply may carry `recall`, a list of names, and those entries are shown in full on the next turn.
- **Matching** is done by the harness with plain word overlap between an entry and the current facts, dialog, map and text seen (a species, a move, a place, a person), ranked by overlap and then by how recently the entry was written. It is deterministic and needs no second model. A search by embeddings can replace it later if the logs show entries being missed; it would add a second model to every run and has to be made repeatable first.
- **Storage and log.** The knowledge base lives in `knowledge.json` in the trial folder and is saved with each checkpoint. Every change is logged in the turn record with the old and new text, so a run shows what the model learned, when, and whether it was right.
- **A trial starts empty.** Trials stay independent. Starting from an earlier trial's knowledge base is a later option for long open runs.

**Commentary** (switch `commentary`). For watching a run, and for telling what the model saw apart from what it decided. The reply gains an optional `comment`, listed first so it is written and streamed first: what the model notices, what it makes of it, how it is going. The prompt names good moments (something it has not met before, a surprise, being stuck or repeating itself) and leaves the choice to the model. It does not ask the model to describe only what is visible or to hide what it already knows about the game; the harness still hands it no game knowledge. A comment longer than `prompt.comment_tokens` (default 60) is cut, and one that is not text is dropped; neither costs the turn its presses, both are logged in `extra["comment"]`, and the model is told on its next turn. The model sees its own comments in the recent-turns history; a comment with the same words as the previous turn's is kept in the log but shown there, and in the watch window, only as a pointer ("the same comment as turn N"), because a model shown its own comment tends to copy it. The switch works with notes or with the knowledge base. Writing a comment before the buttons can change play, so runs with it on are compared only with each other until an on/off comparison has been made.

**Goals set aside.** Each `goals` write replaces the whole list, and in real runs the model swapped a lasting goal for the obstacle in front of it and the goal was gone. So a goal the model's own write leaves out moves to a list of goals set aside (at most 8, with the turn), shown after the goals; writing it again takes it up. A goal is not set aside when the new goals only reword it, and a set-aside goal that rewords one already on the list replaces it (word overlap of 0.7 over the shorter text); the display text "(set aside on turn N)" is stripped from anything the model writes back. The model does nothing new on a normal turn; a reflection may send `set_aside` to take off the ones that are finished.

**Pinned goals.** Replayed over the real log, the set-aside list still loses a lasting goal: the model's own reflection rewrote the list without it 26 turns after it was set aside. So the person running the game has a list of their own, at most 5, set with the operator kind `pinned`. It is shown before the model's goals under "Goals set by the person running this game", no reply can change it, a model goal with the same words is left out of the model's list, and a pinned goal is never set aside. Setting it marks the trial assisted.

**Reflection** (switch `reflection`, needs the knowledge base). At natural pauses the harness makes a separate model call that presses no buttons and only asks the model to update its goals and entries:

- when the adapter marks a moment with a plain label in the act result (the core does not know what a battle is). For FireRed this was every battle's end until Nov 29, 2026, which in a forest meant one reflection per wild encounter (108 of 142 reflections in one night); since then the FireRed adapter asks only after a battle that was lost, was against a trainer, saw one of the player's Pokémon faint, changed the team (a level, a move, a species, a catch) or was the first against that species in the trial;
- when a milestone is reached;
- every 40 turns in which neither happened.

The call shows what happened since the last reflection (the text seen, the actions and their results), the facts, the goals and the entries with a larger budget, and asks what the model learned that will still be true 100 turns from now. It has its own token cap (600) and its own seed, is logged in full, and its time and tokens count toward the turn it follows. It never touches the emulator, so a replay is unaffected. For the same reason it runs at the start of the next turn, after that turn's ordinary observation, and never observes the game an extra time; a reflection due on the trial's last turn is skipped and logged as skipped. Entries are matched only against text the same prompt shows the model, so the choice of entries cannot reveal something a switch hides.

**Images.** Only the current screenshot is sent. Older frames stay on disk for the log.

## Stuck handling

The harness escalates through three levels before it asks for a human. Loops are the most common failure, so level 1 ships in version 1.

| Level | Trigger | Response |
| --- | --- | --- |
| 1. Nudge | The current fingerprint has occurred 3 or more times in the last 10 turns | Add a line: "You have been in this exact situation 3 times recently. Try something different." |
| 1b. Area notice | Fewer than 2 (`stuck.area_min_new`) of the last 12 turns (`stuck.area_turns`) brought anything new: a part of a place not stood in before, a person talked to for the first time, new text (numbers in it do not count), a kind of item never held, a bigger party, a story flag, a species never fought. The team's condition is not something new: HP, PP, status, experience, levels, money and quantities are left out, because a won battle or a step of poison damage otherwise hides pacing (it did, for hundreds of turns of a real run). Turns spent in a battle are not counted at all, and the notice never fires on a turn that itself met something new. Repeats every 12 counted turns while that holds. A trickle of one new thing now and then does not reset it (the first rule, 20 turns in a row with nothing new, never fired in a real run for that reason) | Add a line: "For the last 12 turns you have met almost nothing new: no new ground, person or text. ... consider that the idea behind what you are trying may be wrong." With `exploration_map` on it is followed by what the exploration memory holds as not tried in this place (exits not used, people not talked to, sides not seen). With `reflection` on, a reflection runs at the start of the next turn. Shown under `loop_detection`, joined with the nudge when both fire, and counted as a stuck event |
| 2. Rethink | No progress for 150 turns | Separate call: restate the goal and list three options not yet tried; result replaces the goal note |
| 3. Ask for help | No progress for 500 turns | Save a checkpoint, flag the trial, notify the operator, and keep playing unless configured to pause |

The turn counts are starting guesses. The area notice was added after a run in which the model paced one corner of the first town for about 90 turns: it almost never stood on the same tile facing the same way three times in ten turns, so level 1 stayed silent.

**State fingerprint.** Map, position, facing and game mode. In the "other" mode, where those do not change, it also includes the dialog text and a hash of the screenshot. Counting recurrences catches two-step loops, such as walking in and out of a door, that a "same as last turn" check misses.

**Progress.** Any of these counts:

- A map not visited before in this trial.
- A tile not visited before on the current map.
- A milestone or a new progress flag.
- A change in party experience, party size, items or money.

Battle-heavy stretches such as a gym or S3 therefore count as progress without a map change.

**Human intervention.** The operator reaches a running trial through its `operator/` folder. The watch window writes there, and so does `python -m harness operator TRIAL_OR_RUN_DIR KIND [TEXT]`; a plain file `operator/<kind>.txt` works as well. Commands are queued one per file (written under another name and renamed into place, read by the loop alone, deleted before they are applied), so none is lost or applied twice. They are read at every turn boundary, and every 0.1 s while paused; waiting never steps the emulator.

- `pause`, `resume`, `step`: hold the loop before its next model call, continue, or play exactly one turn and hold again. `run --paused` starts held. Pausing is not an intervention.
- `press`: the operator plays. Each press goes to the game alone, with no early stop. A burst of up to 12 presses is one turn record with no model call (`intervention.kind = "manual"`, per-press results in `extra["manual"]`). The model's history then says a human took the controls and what they pressed.
- `hint`: a typed hint, labelled as coming from a human, shown in the next `prompt.hint_turns` (default 3) prompts the server answers, with the turn it was given on after the first. In a real run a hint shown once was not acted on in that turn and was gone by the next.
- `pinned`: replace the pinned goals (see Prompt and memory); no text clears them.
- `quit`: at the next turn boundary, or at once while paused, write a kept checkpoint as `save.txt` does and end the trial as `stopped` and the run with it. Not an intervention that assists. In the window: Ctrl+Q.
- `goals`, `side_goals`, `set_aside`: replace that list of the knowledge base (one entry per line, at most 5). Goals a human replaces are not set aside. Logged with old and new like the model's own changes, marked `"by": "operator"`. The next prompt says once, under "Change made by a human", that the list was replaced. Refused, and not an intervention, when the run keeps no such list.
- `command`: one line for the adapter's testing tools (`Adapter.operator_command`). For FireRed: `give` and `take` an item, `bag`, `money`, `flag`, `var`, `heal`, `help`. They write RAM between frames the way the game's own routines would, only while the player stands free in the overworld. The next prompt says a human changed the game with a testing tool. Moving the player to another map and changing a level or species are not offered: no safe way by writing memory was found.
- `load_checkpoint`: the file name of an earlier checkpoint to load.
- `save` (file `save.txt`): see below; not an intervention.

Every intervention is logged with its turn number. A trial with a hint, a checkpoint load, manual presses, a goals change (pinned goals included) or a command is marked assisted and is excluded from pass rates. `python -m harness replay` repeats manual presses and commands at the same points and compares their results.

In the watch window: Space pauses and resumes, N plays one turn, F2 takes the controls and gives them back (arrows, Z = A, X = B, Enter = START, Backspace = SELECT), G edits the goals and Shift+G the side goals (Ctrl+Enter saves), H types a hint, C types a command and shows its answer, I opens the inspector (the exact prompt sent, the raw reply and thinking, each model call's numbers, the presses and their details, the stuck detector's status), F5 saves, F1 lists the keys.

**Checkpoints.** The harness saves a state every 50 turns (`run.checkpoint_interval`; 100 until Nov 28, 2026) and at every milestone, and rewrites one rolling checkpoint, `latest.state`, at the end of every turn (about 8 ms; it changes nothing in the game), so a run that is stopped or crashes loses at most the turn in progress. Beside each state are the adapter's state (milestones, exploration memory), copies of the knowledge base and the notes, and the loop's state. However a run ends, its last lines say what is on disk, read back from the trial folder and not assumed ("Saved through turn N (file).", and which turns were played but not saved after a second Ctrl-C), and the exact command that continues it.

**Saves and resuming.** `python -m harness run CONFIG --resume SOURCE` starts a new run from a checkpoint with whatever model and switches CONFIG names. SOURCE is a save name, a `.state` file, a trial folder or a run folder (its newest checkpoint). Turn numbers continue from the save, milestones reached before it never fire again, and there are no idle frames at the start. The model's memory (knowledge base or notes, and the exploration memory) is carried over by default; `--fresh-memory` starts all of it empty; when the save holds one kind of memory and the config uses the other, that memory starts empty and the run says so. The turn history always starts fresh. The stuck detector's counters start at zero, but with the memory carried over it keeps what it had met by the save, so ground the earlier run covered is not new again. A resumed trial is a continuation with no pass milestone unless `--scenario` is given; it is labelled `resumed_from` in `run.json` and `trial.json`, keeps a copy of its start files in `trial_1/start/` so it replays on its own, and stays out of scenario pass rates unless a scenario was named. A different model inheriting a memory it did not write is a different condition from one that built its own: compare such runs only with each other. `python -m harness save SOURCE NAME` copies a checkpoint into `saves/NAME/` and `python -m harness saves` lists them. During a run, `operator/save.txt` (optionally holding a name) or F5 in the watch window saves at the next turn boundary; this is logged as an operator action of kind `save` and does not make the trial assisted.

## Model client

The harness speaks to any local server with an OpenAI-compatible chat endpoint that accepts images, so changing models means changing one config block. The config holds the base URL, model name, temperature, seed, output token cap and thinking level.

**Model ladder.** Get everything working on the top rung first, then walk down.

| Rung | Model | Runtime | Purpose |
| --- | --- | --- | --- |
| Ceiling | Qwen3.8-Flash-Next (125B mixture-of-experts, about 6B active per token) | Strata | Proves the harness works; about 20 tokens/s on this machine |
| Mid | A dense vision model of 8 to 9B | llama.cpp with Vulkan, Ollama or LM Studio | Fits in 12 GB VRAM at 4-bit |
| Small | A vision model of about 4B | Same | The interesting range |
| Floor | A vision model of 2B or less | Same | Expected to fail; shows where the floor is |

Pick the specific small models when you reach that phase. The list changes month to month. Model size figures for Qwen3.8-Flash-Next are from [PC Watch's coverage of Strata](https://pc.watch.impress.co.jp/docs/news/2145142.html).

**Structured output.** The client sends the reply schema wherever the runtime supports schema-constrained output. Where it does not, the client validates the reply and retries once. Whether Strata supports it is an open question below.

**Speed budget (estimate, to be measured in phase 3).** At 20 tokens/s a typical 150-token reply takes about 8 seconds and a full 300-token reply takes 15. Prompt processing is the unknown: each turn re-reads about 600 changed tokens plus one image, and its speed on a model held mostly in system RAM has not been measured. Plan on 10 to 20 seconds per turn, so 1,000 turns take 3 to 5 hours. To hold that:

- Cap replies at 300 tokens and ask for one or two sentences of reasoning.
- Set thinking to off or low.
- Keep the prompt order above so the cache covers everything before the history.

## Runs, trials, milestones and logging

A run is a config, a scenario and a number of trials, and it ends with a summary that can be compared with other runs. Short scenarios from fixed starts keep model comparisons to hours, not days.

**Trials.** One trial is one play-through of a scenario. A single trial says little, because the outcome depends partly on luck in the model's sampling and in the game. Each run therefore plays several trials and reports how many passed.

- Default is 3 trials. If the result is split (1 or 2 of 3), run 2 more.
- The emulator is deterministic, so trials must be made to differ on purpose. Each trial gets its own model seed and idles a random number of frames (0 to 600) before the first turn, which shifts the game's random numbers.
- Temperature is small but not zero, so the seed has an effect.
- The seed and frame offset are logged. Any trial can be replayed exactly.
- A trial ends as soon as the scenario passes.
- `python -m harness replay <trial folder>` re-plays a logged trial without a model and reports the first turn where anything differs.

**Scenarios for FireRed.** Budgets are guesses to tune after the first runs.

| Scenario | Starts at | Passes when | Budget (turns) |
| --- | --- | --- | --- |
| S1 Leave home | Bedroom, after the intro | Player is outdoors in Pallet Town | 100 |
| S2 Get a starter | Outdoors in Pallet Town | Party holds one Pokémon | 300 |
| S3 First battle | Oak's lab, starter just chosen | Rival battle is over | 100 |
| S4 Pokédex | Oak's lab, after the rival battle | Pokédex obtained | 1,000 |
| S5 First badge | Viridian City, with Pokédex | Boulder Badge obtained | 5,000 |
| Open run | Bedroom, after the intro | Runs until the budget ends | Set per run |

**Save states.** Made once, with text speed set to fast and battle animations off to cut turns spent on waiting. States come from a scripted input sequence starting at power-on, so they can be rebuilt exactly; any the script does not reach are made by hand in the manual-play tool. Each is stored with the mGBA version that made it.

**Milestones.** Detected from RAM, never from the model's own claims: left the house, starter obtained, rival battle done, reached Viridian City, Pokédex obtained, reached Pewter City, Boulder Badge.

**Run folder.** `runs/<date>_<model>_<scenario>_<preset>/` holds:

- `config.toml`: a copy of the full config, including every help switch and the mGBA version.
- `summary.json`: the result across trials.
- `trial_<n>/`: one folder per trial, holding:
  - `turns.jsonl`: one record per turn.
  - `frames/`: one PNG per turn.
  - `notes.md`: the model's notes as they stand.
  - `checkpoints/`: save states.
  - `trial.json`: seed, frame offset, pass or fail, and milestones with the turn each was reached.

**Turn record.** Each line of `turns.jsonl` holds the turn number, time, frame count, facts, full prompt, raw reply, parsed actions, presses actually executed, stop event, feedback line, latency, token counts, stuck level and any intervention.

**Summary metrics.** Passes out of counted trials (a trial is not counted if it ended in an error, was stopped, or was assisted), median turns to pass, milestones reached per trial, invalid-reply rate, stuck events per 100 turns, assisted trials, seconds per turn and tokens per turn.

## Help switches

Every form of help is a boolean in the config, and every run records which were on. This is what turns "how small can the model be" into a result per level of help.

Switches control only what the model is shown. The harness always reads RAM for stop events, settling, milestones and logging, whatever the switches say. The exceptions are switches for help that acts on the model's behalf: `auto_advance_text` and `pathfinder`. The loop hands the first to the adapter; the second is checked where the reply is parsed, so the adapter only ever gets a walk when it is on.

| Switch | Default | What the model gets | Built in phase |
| --- | --- | --- | --- |
| `screenshot` | On | The game image | 3 |
| `ram_facts` | On | Location, party, badges and game mode as text | 3 |
| `dialog_text` | On | The text currently on screen, decoded from RAM | 3 |
| `action_feedback` | On | What the last action did | 3 |
| `loop_detection` | On | Nudges when stuck and area notices; the third notice within `stuck.escalation_turns` (30) is an escalation that states the loop in counts, lists the goals with their ages and asks which is finished or wrong, and with `reflection` starts a reflection on those questions (the rethink) | 4 |
| `notes` | On | Its own persistent notes | 4 |
| `knowledge_base` | Off (opt-in, in no preset yet) | Goals and named entries the model writes, corrects and deletes; replaces notes Goals carry the place and turn they were written and a stale mark after `prompt.goal_stale_turns` (60); the reply field `done` removes a finished goal for good. A goal the same reply also lists is kept the first time and the model is told; the second time `done` is obeyed. | Built |
| `reflection` | Off (opt-in, in no preset yet) | Extra calls at pauses that ask the model to update its knowledge base | Built |
| `commentary` | Off (opt-in, in no preset) | Nothing: it adds an optional `comment` to the reply, the model's own remarks for people watching | Built |
| `side_goals` | Off (opt-in, in no preset; needs `knowledge_base`) | A second list beside the goals, "things to look at when you are near them", which the model writes with the reply field `side_goals` (at most 5, replaces the whole list) and sees right after its goals | Built |
| `place_notes` | Off (opt-in, in no preset; needs `knowledge_base` and `ram_facts`) | A list of notes per place that the model adds to with the reply field `place_note`, shown while it is in that place | Built |
| `turn_summary` | Off until built | A running summary of older turns | 4, if needed |
| `notes_review` | Off until built | A periodic check of notes against facts | 4, if needed |
| `grid_overlay` | Off | Coordinate labels drawn on the screenshot | 7 |
| `tile_grid` | Off (on in `full`) | A text map of the tiles on screen: open ground, walls, doors, grass, ledges, signs, people and objects, with coordinates. It shows only what the picture shows: no hidden items, no door destinations | Built |
| `auto_advance_text` | On | The harness pages through text that only waits for a button, stops at any question or menu, and shows the model what was said | Built |
| `exploration_map` | Off (on in `full`) | What the model has seen of the current place in coarse blocks (5 by 5 tiles: not seen, seen, walked, here), the exits it has seen and where the used ones led, the people and things with a script it has seen there and whether it has talked to each, and the other places it has been with their unused exits. Only what has been on its screen: the size of a place and the destination of an unused exit are never shown. About 75 to 160 tokens | Built |
| `pathfinder` | Off (opt-in, in no preset; needs `ram_facts` or `tile_grid`, where the coordinates are shown) | An `actions` item `{"walk_to": [x, y]}`: the harness finds a way over the current place as the game holds it and presses the directions, under the normal stop events. A target that cannot be stood on (a person, a sign, a counter) means the nearest tile beside it, facing it; a door or stairs means going through. A walk counts as one press, is at most 64 steps, and the items after it run when it arrives, so a walk and an A talk to someone in one turn. The feedback says how far it got and nothing about the route. A second item, `{"go_to": "name"}`, walks toward a place the player has already been, by its name (an exact name, else a part found in only one name; case and accents ignored), following only exits the player has used or came in by. It goes through one exit per item and the feedback names the next place and says to send it again; an unknown or ambiguous name presses nothing and lists the names that would work. When 3 of the model's last 5 played turns ended blocked, the prompt's notice reminds it that both walks exist (at most every 5 turns, under `loop_detection`) | Built |
| `walk_around` | Off (opt-in, in no preset; needs `pathfinder`) | Help that acts: a blocked leading run of direction presses is walked around to the tile the run would have ended on, within `walk.around_steps_per_press` (2) × presses + `walk.around_extra_steps` (4) steps, never off the map, into a warp or over a ledge the run would not have jumped. The loop passes it to `Adapter.act`. Under `pathfinder` the explored and untried texts also carry the planner's marks for the current place (no way found, long ways, how a door is entered), and a walk with no way says why. |
| `explore_target` | Off (opt-in, in no preset; needs `exploration_map` and `pathfinder`) | One line naming, as a tile to walk to, the first of: a way out of the place seen and not used, a side of the place not seen, ground not walked, the exit toward another place with something left; kept until reached (`Observation.target_text`) |
| `visit_record` | Off (opt-in, in no preset; needs `exploration_map`) | Visit counts and the last visit's content after a change of place (`ActResult.visit_note`), and the last places in order (`Observation.route_text`) |
| `goal_check` | Off (opt-in, in no preset; needs `knowledge_base` and `ram_facts`) | Under each goal or side goal that names coordinates, the adapter's sentence about what is at them now (optional adapter method `spot_of(text, about)`), in the turn's prompt and the reflection's. Asked and logged always (`extra.goal_notes`) |
| `event_log` | Off (opt-in; needs `ram_facts`) | `Observation.events_text`: the moments the game's state changed, with the game's text, in a section before the goals. Logged always (`extra.events_text`) |
| `asked_line` | Off (opt-in; needs `ram_facts`) | `Observation.asked_text`: the newest thing the game asked of the player that still stands, right before the goals. Logged always (`extra.asked_text`) |
| `goal_review` | Off (opt-in; needs `reflection`) | A reflection must give every goal keep, done or drop (`review`); `prompt.goal_review_keeps` and `prompt.goal_review_limit` (`plan`: a keep at the limit needs a new plan; `drop`: it is refused, and the harness sets the goal aside if the model still keeps it). The one place the harness changes a goal itself `prompt.goal_review_turns` (0): the keeps that reach the limit must also span this many turns. |
| `goal_ladder` | Off (opt-in; needs `knowledge_base`, `reflection`, `ram_facts`, `loop_detection`; not with `goal_review`) | Where a stuck notice would start a reflection, short closed questions about one old goal, each with evidence from the record: done, blocked, a step missing, too early, worded wrong, then what to do differently. An answer changes the goal (taken off, made to wait, reworded); a waiting goal comes back when the game's story state changes, or its block is gone. `prompt.ladder_min_age`, `ladder_gap`, `ladder_limit`, `ladder_max_tokens`, `ladder_unreal`. |
| `explore_action` | Off (opt-in; needs `pathfinder`, `exploration_map`, `loop_detection`) | Help that acts, gated by the stuck detector: `{"explore": true}` walks to the exploration target through at most one exit. Offered only on a turn that shows a stuck notice and the next `prompt.explore_turns` (2) turns; one walk uses the offer up. The core decides per turn whether it is offered and tells the adapter. Stop event `explore_unavailable` when sent outside the window. |
| `menu_choice` | On in `full` and `text_only` since Dec 1, 2026 (needs `dialog_text`; a preset leaves it off when `dialog_text` is off) | Reply item `{"choose": "NAME"}` picks a menu entry by name, the adapter driving the cursor; menus are shown as lists. Several in one reply go on from menu to menu (BAG, an item, USE), but never onto a yes/no question, which the model is shown first. Help that acts for the model, like the pathfinder `prompt.choice_types` (off) adds each move's type to the list; the screen shows only that of the move under the cursor. |
| `thinking_on_demand` | Off (opt-in, in no preset) | Thinking is on only for a turn that shows a notice or follows an invalid reply; `model.thinking_max_tokens` caps it |

**Map style.** `prompt.map_style` (default `grid`) picks how the adapter writes the text map: `grid`, `spans`, `sparse`, `rays`, `cells` or `compass`. It is a presentation choice, not a help switch: every style holds the same tiles. `tools/probe_map.py` measures how well a model reads each.

**Presets.** Four named sets cover most comparisons:

- `pixels_only`: the screenshot, plus the model's own last 6 action lists with no feedback. Without that history the model would have no memory at all, and its own past output is not help from the harness.
- `baseline`: the version 1 defaults above, plus auto-advancing text.
- `full`: every built switch on that is not opt-in, which today is `baseline` plus the text map, the exploration map and `menu_choice` (picking a menu entry by name). `menu_choice` joined on Dec 1, 2026, the user's decision: Gemma 4 12B won 10 of 10 trials of two battle tests with it and 5 and 2 of 10 with buttons, and no model tried did worse with it. Runs before that date under `full` or `text_only` used buttons; each run's `config.toml` records the value.
- `text_only`: `full` with the screenshot off, for models that cannot read pictures and to measure what the picture adds.

The knowledge base and reflection are in no preset until a real run has checked them. A config must leave the model something to go on: the screenshot, the facts or the text map.

## Build order

Eight phases, each with a test that says it is done. Phases 1 to 5 are version 1; the experiment itself starts at phase 6.

1. **Bridge.** First prove the libmgba Python bindings build and load the ROM; if they do not within a day, switch to the Lua socket fallback. Then a script loads a save state, presses a scripted sequence, saves screenshots and reads the game code. Done when 1,000 presses run without a dropped or doubled input, and running the same script twice gives identical final frames.
2. **State reader for FireRed.** Facts, game mode, idle detection, dialog text and the manual-play tool. Done when the printed facts match the screen while you play by hand from Pallet Town through Route 1 and one wild battle, and the mode is right through a dialog, the start menu and a battle.
3. **Minimal loop on the ceiling model.** Screenshot, facts, dialog text and feedback, with no memory. Done when 200 turns run unattended with no crash and under 2% invalid replies, and seconds per turn are measured.
4. **Memory and stuck handling.** Notes, history and the level 1 nudge first. Add summary, notes review and rethink only if logs show the need. Done when the ceiling model passes S1 and S2 in at least 2 of 3 trials.
5. **Scenarios, trials and summary.** Done when one command runs a named scenario for N trials and writes `summary.json`.
6. **Model ladder.** Run S1 to S3 on each rung with the `baseline` and `pixels_only` presets. Done when there is a pass-rate table per rung and preset.
7. **Extra help.** Add the tile grid, exploration map and pathfinder in that order, each only if the ladder results call for it.
8. **Second ROM profile.** Add Emerald or LeafGreen. Done when S1-equivalent passes with no change to the core. This is the test of the adapter boundary.

**Talking to people.** The button text for the game ends with one general sentence: people often say what to do next, give or sell things, or stand in the way until something is done, and talking to someone new is rarely wasted. It names no person, place or goal. Added at the user's request after runs in which the model almost never talked to anyone; it is in every preset.

## Ideas for later

From the user while watching the first long runs (Nov 28, 2026). None is built. Each would be its own switch or setting, off by default, because each changes what the model is told or how it behaves.

- **Tastes.** The model keeps likes and dislikes in its memory ("I like this design", "I like poison types") and lets them colour its team. They must stay soft: a taste may tip a choice, never rule a Pokémon or type out.
- **Nicknames.** A light nudge to name its Pokémon when the game offers. The naming screen is read (name so far and cursor); typing a name takes many presses.
- **Its own name.** A scenario that starts at the new-game intro, so the model picks its gender, its name and the rival's name. Today every state starts after the intro with RED and BLUE.
- **A character.** A voice the model plays in its `comment`, set in the config. Reasoning and actions stay plain. After the mechanics have settled.
- **A character sheet the model writes itself** (the user's fuller version of the two ideas above, Nov 29, 2026). At the start of a game the model chooses its own leanings the way a player picks stats: types it likes and dislikes, and traits such as aggressive or defensive, loves to explore, outgoing or shy. The traits are meant to show in play as well as in the commentary: an outgoing character talks to more people, an explorer wanders more, an aggressive one keeps attacking at low HP. The character can be one of a preset list or a backstory the model writes, and the backstory may grow as the game goes on. The model may change its traits when play gives it a reason, for example becoming more careful after losing to a wild Pokémon. Likely shape: one short block in the knowledge base that the model owns (traits and a few lines of backstory, capped at roughly 100 to 150 tokens so each turn's prompt grows little), written in one call before the first turn and editable in reflections. Open points: the wording must keep traits as leanings and never rules (see Tastes); a run with a character plays differently, so it is a separate condition and stays out of measured comparisons.
- **Shiny notice.** When a wild or own Pokémon is shiny (pret `IsShinyOtIdPersonality`), the facts say so, so the model can try to catch and use it. About 1 in 8192 encounters, so it needs a constructed test.
- **Spoken comments.** A local text-to-speech voice for the `comment` in the watch window, for a broadcast.

## Open questions and risks

Five things are unverified, and three of them could change the design.

Could change the design:

- [ ] **Do the libmgba Python bindings build and run here?** Tested first in phase 1. If not, the Lua socket fallback applies and human control through the mGBA window comes back as an option.
- [ ] **Does Strata accept images on this card, and how fast is prompt processing?** Its server source says standard image parts work. Run `tools/probe_model.py` once the model is up. The schema half of this question is closed: Strata accepts a JSON schema but does not constrain decoding, and a failed schema reply loses the model's text, so the harness uses validate-and-retry with Strata.
- [ ] **Can the ceiling model pass S1 and S2 with baseline help?** If not, build the tile grid before walking down the ladder, since smaller models will not do better.

Need a measurement or a decision:

- [ ] **Prompt processing speed on the ceiling model.** Measure in phase 3; it decides whether the 10 to 20 seconds per turn estimate holds.
- [ ] **Small-model runtime on AMD and Linux.** Confirm llama.cpp with Vulkan, or Ollama, runs the mid and small rungs with image input at usable speed.

Closed since v0.1:

- **Start point.** Runs start after the intro. Starting from power-on, with the name-entry screen, can be added later as its own scenario.
- **Screenshot round trip.** Gone with the in-process bridge.
- **Game mode from RAM.** Now a phase 2 deliverable.

Standing risks:

- **Budgets and thresholds are guesses.** Every turn count in this spec should be revisited after the first ten runs.
- **Three trials is a coarse measure.** It separates "always", "sometimes" and "never", and no more. Add trials before drawing finer conclusions.
- **Models have seen this game in training.** Larger models likely remember more of it, so the ladder measures recall as well as play. "No guides in the prompt" does not remove that.
- **ROM revision.** Addresses differ between revisions. The harness checks the game code and checksum at start and refuses a ROM it has no profile for.
- **Version 1 may be too thin for any small model.** That is a valid result, and the switches in phase 7 exist to find out how much help closes the gap.
