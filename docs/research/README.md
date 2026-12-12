# Research notes: what we tried and what we measured

This folder is a short record of the experiments behind the harness, so that you do not have to repeat them. It covers November 28 to December 12, 2026, when about twenty models played Pokémon FireRed through the harness, from 9B local models to hosted and subscription models, and dozens of help switches were built and tested.

The full engineering log is `AGENTS.md` at the repository root: every work package (WP) has a paragraph on what it does and what was checked. These pages pull out the results. Each number carries its source in brackets: a WP number from `AGENTS.md`, a file in `docs/`, or "night notes" for the orchestrator's notes of the last nights, which are not in the repository.

## How to read these pages

- A **game** is one long play-through, often resumed several times; turn numbers continue across resumes.
- A **bench test** is a short trial from a fixed save with a pass condition and a turn budget, over several seeds. A **probe** rebuilds logged prompts, changes one thing, and samples the model again (see [how-to-measure.md](how-to-measure.md)).
- "3/9" means 3 passes in 9 trials. p values are those of the original analysis.
- One game per setup says very little: the same model with the same help got its starter at turn 27, 42 or 176 depending on the seed. Treat single-game results as anecdotes.
- Named milestones end at the Boulder Badge; later badges come from the badge flags.

## Headline lessons

Capable models can finish the game with the harness's help: gpt-6.2-astra reached the credits at about turn 3,589. Small local models stall early, and rarely because they cannot read the screen: they hold on to a wrong goal or a wrong belief from their own notes. More descriptive text in the prompt (memory entries, recaps, a ledger of what was learned) did not change what a 35B model did in three replay probes. What changed behaviour was: fixing places where the harness said something false; turning a free decision into a closed choice (menu entries picked by name); a fact the model gathered itself, shown at the moment it decides (its own failed catches); a pinned goal with a clear finish line; and, for capable models, a scoped tip. Tips shown with no goal tied to them were mostly ignored. Late in the game, puzzles that reset (Victory Road's switches) and teams carried by one Pokémon stopped even the strongest models.

## Pages

- [models.md](models.md): every model tried, its help level, how far it got, speed and cost where known.
- [what-helped.md](what-helped.md): switches and changes with a measured effect.
- [what-did-not-help.md](what-did-not-help.md): what was not shown to help, and why we think it failed. Read this first if you plan an experiment.
- [open-problems.md](open-problems.md): what still stops models, and ideas not yet built.
- [how-to-measure.md](how-to-measure.md): the bench, probes, log audits and other tools.
