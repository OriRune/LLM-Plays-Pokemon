# Two 12B runs on one GPU server (plan, Dec 4, 2026; not run yet: the GPU is in use)

The user's question: can two 12B runs share the machine? A second copy of the 12B on the CPU would take
3 to 5 minutes a turn (estimate) and fight BOINC for the cores, so the first thing to test is one llama-server
on the GPU with two parallel slots (`-np 2`): the weights are loaded once and the two runs' requests are
batched together.

## What we know before starting

- Model: Gemma 4 12B QAT Q4_0, 7.0 GB file; picture reader (mmproj) runs on the CPU (`--no-mmproj-offload`).
- Today's server: `-c 16384 -np 1 --cache-ram 0 -fa on -ngl 99` on the ROCm build (`tools/serve_model.py show gemma12q4`).
- The 12B's prompts in its last 500-turn game: median 6,491 tokens, 95th percentile 13,508, max 14,630.
  So each slot needs about 16K. With `-np N` llama-server splits `-c` between the slots, so two slots
  need `-c 32768`.
- `serve_model.py` always writes `-np 1` and refuses to start while another model server runs; both are
  fine for this test, since it is one server.

## Steps

1. **Code (orch, before the GPU is free).** `serve_model.py start/show --parallel N`: writes `-np N` and
   `-c ctx×N`, so `--ctx` stays per run; says that no measured placement covers it. Tests for the argv.
   The harness needs nothing else: two runs are two processes calling the same URL.
2. **Fit.** Start with `--parallel 2`. Read GPU memory (`rocm-smi --showmeminfo vram`) and the server's KV
   lines. If it does not load: `--kv-unified` with `-c 24576` (one shared pool; the two runs rarely peak
   together), then KV cache at q8_0 (changes outputs, so a last resort).
3. **Speed.** Two short bench trials (H3, seeds 1001 and 1002, budget 30 turns, `bench_12b_later_base.toml`):
   - A: one after the other on today's `-np 1` server;
   - B: both at once on the `-np 2` server.
   Compare wall time per turn and combined turns per hour; per call, the server's prompt and generation
   speeds from `extra.model_calls`.
4. **Same replies?** Is seed 1001 alone on the `-np 2` server reply-for-reply the same as on `-np 1`
   (temperature 0, seed 42)? Batching can change the arithmetic. If not, note it: comparisons must not pair
   trials across server set-ups (already so for Strata).
5. **Timeouts.** A call can wait while the other run's prompt is read. Watch `latency_s`; if any call
   comes near `request_timeout_s` (120 s), raise it for two-slot configs.

## Decision

Adopt two slots for 12B bench work if B gives at least 1.3x the combined turns per hour of A, with no
error, timeout or skipped turn that A did not have. Otherwise stay at one slot. The CPU copy is tried only
if the user wants a run beside Strata, after pausing BOINC for a fair measure.

Cost: about one hour of GPU, no hosted calls.
