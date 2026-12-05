# Serving a local model for the harness

`tools/serve_model.py` starts one of your llama.cpp models the way `moe` does and writes the harness config for it.
Strata (port 8080) cannot serve these models; this tool listens on port 8081 by default.

    .venv/bin/python tools/serve_model.py list
    .venv/bin/python tools/serve_model.py show qwen
    .venv/bin/python tools/serve_model.py start qwen --write-config
    .venv/bin/python tools/probe_model.py configs/models/qwen.toml     # in a second terminal
    .venv/bin/python -m harness run configs/models/qwen.toml

- `list`: every model in the registry with file size, whether the file exists, runtimes, your own note and whether a
  picture reader was found.
- `show KEY`: prints the exact command and environment, why that runtime and placement row were chosen, the memory
  the placement needs next to what is free now, and a plain warning if it will not fit (for example "another model
  server is running"). It starts nothing. Add `--write-config` to write `configs/models/KEY.toml` as well.
- `start KEY`: the same checks, then runs the server in the foreground until Ctrl-C. It refuses when the port is in
  use, a file is missing or memory does not fit, unless you pass `--force`. Stop Strata first
  (`strata launch --stop`): it holds the GPU and most of the RAM.

Options: `--ctx N` (default 16384; the harness prompts are 1,000 to 3,000 tokens), `--port N`,
`--mmproj PATH|auto|none`, `--mmproj-gpu`, `--runtime NAME`, `--thinking auto|off|low|medium|high`,
`--registry PATH` (or the `MOE_REGISTRY` environment variable; default
`/home/orion/Documents/agent-harness/agent_models.linux.json`), `--mmproj-dir DIR` (search another folder).

`--parallel N` (WP6.4, for two runs on one server) writes `-np N` and `-c` = `--ctx` x N, so `--ctx` stays the context
of one run; the placement row is still picked for one run's ctx (so `-ngl` stays), the summary warns that no measured
placement covers N slots, and the memory checks assume one slot. `--kv-unified` (needs `--parallel 2` or more) adds
llama-server's `--kv-unified` and keeps `-c` as given: one KV pool shared by the slots.

## How the command is built

It mirrors `moe/backends.py` (`runtimes`, `pick_place`, `server_argv`, `server_env`, `check_ram`, `check_vram`):
the first usable runtime in the model's own `runtimes` list (else the registry order; the executable and every file
in `needs` must exist), the smallest placement row for that runtime whose `ctx` covers the request (no row: llama.cpp
places the model itself and the memory numbers are guesses), the same flags in the same order, and an environment
with every `LLAMA_*`, `GGML_*`, `HSA_*`, `HIP_*` and `ROCR_*` variable removed before the runtime's own are added.
For every model in the ten-model ladder the generated command matches the one `moe` builds, flag for flag, at
16k, 32k and 64k, apart from the additions below.

Differences from `moe`:

1. `--mmproj FILE --no-mmproj-offload` is added when a picture reader is used (moe's own media path also keeps the
   projector on the CPU; `--mmproj-gpu` turns that off). The reader's file size is added to the RAM need.
2. `--chat-template-kwargs '{...}'` is added for a model whose registry entry has `template_kwargs` or
   `think_on` / `think_off` (Mistral Small 4, GPT-OSS 120B). `moe` sends these with every request; the harness
   sends only `enable_thinking` and a `reasoning_effort` level, so the rest becomes the server's default.
3. The context is 16384 unless you say otherwise, not the registry's `ctx`.

## Picture readers

The registry has no `mmproj` field. With `--mmproj auto` the tool looks in `/media/orion/WD Elements/Models_archive`
(three folder levels down), `~/strata-models/models` and the model's own folder. A reader matches when the family,
version and size in its name are all in the model's name and include a size such as `27b` or `e4b` (so an E2B reader
never matches an E4B model). With several matches it prefers the one beside the archive copy of the model, then the one
whose file name names the model, then the smaller file, and it prints which it picked. When the match is for the base
model of a fine-tune (Qwen3.8 27B for the GSQ-RCO IQ2_S file) it says so: the vision tower is usually unchanged, but
that has not been tried. Without a reader the model gets text only and the written config uses
`preset = "text_only"`.

## The written config

`thinking_style = "chat_template_kwargs"`: llama-server reads `enable_thinking` per request (this is what `moe` sends
and it comes back in `reasoning_content`). `thinking = "off"` and `max_tokens = 300`, except for GPT-OSS, which cannot
turn reasoning off: it gets `thinking = "low"` and `max_tokens = 1500`. `json_schema = true` for models that do not
think (llama.cpp turns the schema into a grammar), `false` for GPT-OSS and Nemotron, where a grammar may clash
with the thinking phase; try `true` after `tools/probe_model.py` shows it works. Paths in `[run]` are relative to
`configs/models/`.

Regenerate a file with `--write-config`; it is checked with the harness's own `load_config` as it is written.

## Models the registry does not list

The registry belongs to the user's other tool and is never written from here. A model this project
wants to serve that is not in it goes in `tools/models_extra.json`, in the same entry format; an entry
whose key the registry already has is ignored. It holds `gemma12q4` (Gemma 4 12B QAT Q4_0, 7.0 GB, all
layers on the GPU). Its placement row has not been measured: the memory figures are estimates, so read
the server's own load lines the first time it starts.
