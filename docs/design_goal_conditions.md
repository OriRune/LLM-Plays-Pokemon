# Design for review: goals with a condition the harness checks

Status: the user's decisions are in (Dec 3, 2026, below); the probe comes first. Nothing is built. The user called this "a good
direction to move toward" on Dec 1.

## The problem it answers

A goal is free text, so only the model can say when it is finished, and the small models do not:

- The 12B walked in and out of Oak's lab about 65 times following a goal that was already done.
- It held "Go to Professor Oak's house" for 180 turns. No such place exists; the game never named one.
- Everything built so far to fix this asks the model to judge its own goal again (`done`, the stale
  tag, goal review, the closed questions). Each helps a little or not at all.

The other projects' lesson is the same from both sides: open-red gives each leg of the journey a
condition the machine checks, and llm-plays found that "the model picks what, the harness computes
how" is the split that works.

## The idea

A goal may carry one condition from a small fixed list. The harness checks it from RAM every turn.

```json
{"goals": [{"text": "Go to Route 1", "until": {"in": "Route 1"}}]}
```

| Condition | Met when | Example |
| --- | --- | --- |
| `{"in": "PLACE"}` | the player is in that place | `{"in": "Viridian City"}` |
| `{"at": [x, y], "in": "PLACE"}` | the player stands on or next to that tile | `{"at": [16, 13], "in": "Pallet Town"}` |
| `{"talked": [x, y], "in": "PLACE"}` | a conversation or a reading started at that tile after the goal was written | `{"talked": [5, 4], "in": "Professor Oak's Lab"}` |
| `{"have": "ITEM"}` | the bag holds it | `{"have": "Potion"}` |
| `{"gone": "ITEM"}` | the bag no longer holds it | `{"gone": "Oak's Parcel"}` |
| `{"party": N}` | the party has at least N Pokémon | `{"party": 2}` |

What the harness does with it:

1. **At the write: ground it.** A place or an item must be a name the game has shown the model (the
   exploration memory's places, the bag, items seen). An unknown name refuses the condition and lists
   the names that would work, as `go_to` does today. "Go to Professor Oak's house" would be answered
   on the turn it was written: "No place called that is known. Known places: Pallet Town, your house,
   Rival's House, Professor Oak's Lab, Route 1."
2. **Every turn: check it.** When the condition holds, the goal is taken off and the model is told
   why ("Done: you are in Route 1."). No judgement by the model is needed.
3. **When it cannot hold: say so.** A `talked` at a tile where the person has left, or an `at` on a
   tile with no way to it, shows a line under the goal (the text `goal_check` builds today).
4. **A goal with no condition stays as it is now.** Free text, finished by `done`.

## Why this fits the rules

- **Rule 8 (no game knowledge):** the list is generic, and every name in a condition comes from what
  the game has already shown this model. The harness never proposes a goal or a condition.
- **Rule 7 (pass/fail from RAM):** unchanged; conditions only manage the model's own list.
- **The boundary:** the core treats a condition as an opaque value and asks the adapter two things:
  is this condition valid (and if not, what names would be), and does it hold now. A second game
  brings its own list.
- **Rule 6:** it is behind its own opt-in switch (`goal_conditions`; needs `knowledge_base` and
  `ram_facts`).

## What could go wrong

- **The model may not fill the field.** llm-plays found optional fields get skipped. Requiring it is
  not right either: "find out what to do next" has no condition. Proposal: optional, and the prompt
  shows which goals have none.
- **A condition that is met too easily.** "Talk to Oak" as `{"in": "Professor Oak's Lab"}` is done
  on entry, before the talk. The goal comes off and the model may or may not write the next one.
- **A wrong condition that never holds.** Same as today's stale goal, but the closed questions can
  then show the plain fact ("this needs you in Route 1; you have been in Pallet Town for 60 turns").
- **More prompt text.** The probe of Dec 1 showed that any added section costs the 12B a little.
  The list above is about 80 tokens of rules.

## Test before building (about one hour of model time)

As with the points score: a probe on logged turns first.

1. Take the roughly 150 goals the 12B wrote in the four Dec 1 games. Count by hand how many have a
   condition in this list at all. If under half do, the list is wrong.
2. Rebuild 30 logged prompts where the model wrote a goal, add the rules, and sample the 12B: does it
   attach a condition, is it valid, does it mean the same as the text?
3. Replay the conditions over the logs: how many turns earlier than the model's own `done` would
   each goal have come off, and how many of the long-held wrong goals would have been refused at the
   write (the Oak's house case)?

Worth building if the 12B attaches a valid, faithful condition to at least half the goals that
could have one, and the replay removes at least half the turns spent under finished goals.

## How it relates to the other open ideas

- **The closed questions (WP8.18):** "done already?" becomes a check, not a question, for goals with
  a condition. The other questions stay.
- **"The harness keeps the objective" (item 5):** this is a step toward it that still leaves the
  choice of goal with the model. If conditions work, the harness could later keep a short stack of
  them; if the model cannot even write one, item 5 is the alternative.

## Decisions for the user

1. Is the list above the right first set, or should it be smaller (`in`, `have`, `gone` only)?
2. Should an unknown place refuse the whole goal, or only the condition (the goal stays as free text
   with a note)? The proposal is the second: softer, and it still tells the model the name is unknown.
3. Run the probe?

## The user's decisions (Dec 3, 2026)

1. The list above is the first set, all six conditions; it can change with data.
2. An unknown place refuses only the condition: the goal stays as free text with a note naming the
   known places.
3. The probe runs after the skills bench of Dec 3 (the GPU is busy until then). The probe's tooling
   and its no-model parts (step 1, and step 3 with hand-written conditions as an upper bound) can be
   built before.
