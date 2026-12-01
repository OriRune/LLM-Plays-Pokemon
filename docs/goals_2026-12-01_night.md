# Goals for the night (Nov 30, 22:25 to about Dec 1, 17:00)

The short sheet to re-read at every wake-up and after every context compaction. The reasons, the
user's decisions and the log are in `docs/plan_2026-12-01_unattended.md`; log entries go there, and
the boxes are ticked here.

## The question

Can a small local model (Gemma 4 12B first) get further in the game with one of the new kinds of
help? Answer it per switch, from several seeds on the same save, against the same config without it.

| Switch | Tests that answer it | Compared with |
| --- | --- | --- |
| `menu_choice` | B1 to B6, E5, E6 | `bench_12b_base` |
| `asked_line` | E1 | `bench_12b_base` |
| `goal_review` (limit "drop") | E2, E3, E4 | `bench_12b_base` |

Three seeds a side can only show a large difference. Report passed/trials and turns, say "no
difference seen" when that is what it is, and repeat a promising test with more seeds before
calling it help.

## Goals, in order

- [x] 1. The 12B queue finishes, each step read and logged as it ends. (Changed at 23:26, see below.)
- [x] 2. The hosted Gemma 26B goal-review preview (E2, E4) is read and logged; balance checked.
- [x] 3. Every run is audited. Each "harness wrong" claim is verified in code or emulator before a
      fix; fixes go on a branch, are tested, and are merged.
- [x] 4. Tests that cannot tell the arms apart are repaired or dropped: B4 may be unwinnable with
      its team (0 of 3 in both hosted arms).
- [x] 5. More seeds on whatever looked promising in goal 1.
- [x] 6. Other small local models on the tests that told something: Ornith 1.5 9B, Qwen3.5 9B,
      Gemma E4B, one server at a time.
- [x] 7. Two or three 300-turn 12B games with what helped, against the same without it.
      (Done as one pair of 300 turns and one of 150: a game took 72 minutes.)
- [x] 8. By 16:30: bench table, results page, summary for the user (what was found, what was not,
      what to decide), plan log complete, `main` pushed after the full suite, machine state stated.

If time runs short: cut goal 7 to one game, then goal 6 to one model, then chain steps 6 and 5.
Goals 2, 3 and 8 are never cut.

## Limits (all from the user or the project's rules)

- No bigger local models tonight. No hosted runs that only check consistency. Keep at least about
  $0.50 on OpenRouter; only bench-sized tests there. No other cloud service from the harness.
- The API key goes only into `OPENROUTER_API_KEY` for a run's process: never printed or committed.
- Nothing that names the user or the project goes to an outside service. Commits use the noreply
  address. Push only `main`.
- Never edit, check out or merge in `.claude/worktrees/run1` while a run started there is alive.
- One local model server at a time; full suite only while no local model is generating.
- Nothing is written into run folders by hand, and nothing is deleted to make room: the root drive
  had 13 GB free (99% full) at 22:24. Under 5 GB, stop starting runs and say so in the summary.
- The ROM is never copied, moved or changed. `/mnt/models`, the archive drive and the user's other
  projects and processes are not touched. Port 11434 is never called.
- `sudo`, new dependencies and decisions the spec marks open wait for the user.
- A run that floods errors is stopped (the llama-server pid itself, not its wrapper).

## At each wake-up

1. Read this file. `date`, `bench_chain.steps` (scratchpad), the newest step log, `df -h /`.
2. If a step ended: `tools/bench.py report runs/bench --since ...`, log it, audit it, start the
   next waiter.
3. If nothing is running and goals remain: start the next one.
4. Always leave one waiter or wake-up pending before ending a turn.

## State when written

- The 12B chain is in step 1 (trial 11 of 36), run from `run1` at `1cb4534`; server: llama-server
  on port 8081, pid 2875335.
- The hosted preview (pid 3185355) has finished 1 of 8 trials.
- `main` is at `18f92d1`, pushed, clean.

## Change of plan, Nov 30, 23:26

Errands take about 15 s a turn (the battles about 4), so everything queued was at most about 22
hours with 17 left. Step 2 (E1, base and asked) runs on to its end. Chain steps 3 to 6 and the two
follow-up chains are replaced by `queue.sh` (scratchpad; it writes `bench_chain.steps`):

1. B3 and B5, ten seeds, base / choice / choice without types (`run2`), at most about 1.5 h.
2. E4, then E2, base against `review40`, two seeds (`run3`), at most about 4 h.

Not run: the review arm with the limit as it was (known fault), E3, E5 and E6. After the queue, by
hand: Ornith 1.5 9B and Qwen3.5 9B on B3 and B5 (buttons against choice), then 12B full games with
`menu_choice`. Whatever is cut or not reached goes in the summary as not tested.
